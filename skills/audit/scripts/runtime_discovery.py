"""Find instruction candidates and static model-request bindings without executing the target."""
from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import PurePosixPath
import posixpath
import re
from typing import NamedTuple


_INSTRUCTION_ROLES = {"system", "developer"}
_DATA_ROLES = {"user", "assistant", "tool", "function"}
_DIRECT_FIELDS = {
    "instructions": "instruction",
    "system": "system",
    "system_instruction": "system",
    "systemInstruction": "system",
    "system_prompt": "system",
    "systemPrompt": "system",
}
_REQUEST_SUFFIXES = {
    ("chat", "completions", "create"),
    ("responses", "create"),
    ("messages", "create"),
    ("models", "generate_content"),
    ("models", "generateContent"),
}
_PROMPT_NAME = re.compile(
    r"(?:^|_)(?:system|developer|instruction|instructions|agent)_?(?:prompt|message|template|instructions)(?:_|$)"
    r"|(?:^|_)(?:prompt|instructions|prompt_template)(?:_|$)",
    re.IGNORECASE,
)
_PROMPT_DIRECTORIES = {"prompts", "prompt_templates", "prompt-templates"}
_TEMPLATE_SUFFIXES = {".md", ".mdx", ".txt", ".j2", ".jinja", ".jinja2", ".mustache", ".hbs", ".handlebars"}
_JS_SUFFIXES = {".js", ".cjs", ".mjs", ".jsx", ".ts", ".cts", ".mts", ".tsx"}
_OTHER_SUFFIXES = {".go", ".java", ".kt", ".kts", ".rb", ".rs", ".cs", ".php", ".swift", ".ex", ".exs"}
_CONFIG_SUFFIXES = {".json", ".jsonc", ".yaml", ".yml", ".toml"}
_CONFIG_FIELDS = {
    "instructions", "system_instruction", "system_instructions", "system_prompt",
    "developer_instruction", "developer_instructions", "developer_prompt", "prompt_template",
}
_CONFIG_KEY = re.compile(
    r"^(?P<indent>[ \t]*)(?:-\s+)?[\"']?(?P<key>[a-zA-Z][\w-]*)[\"']?\s*[:=]\s*(?P<value>.*)$",
)
_GENERIC_ASSIGNMENT = re.compile(
    r"^\s*(?:(?:pub|let|mut|var|val|const|static|final|private|public|protected|internal|readonly|String|str|string)\s+)*"
    r"\$?([A-Za-z_]\w*)\s*(?::[^=]+)?[:=]\s*[\"'\x60]",
)
_MAX_SOURCE_CHARS = 1_000_000
_MAX_JS_TOKENS = 100_000


def _locator(path, start, end=None):
    return {"path": path, "start_line": start, "end_line": start if end is None else end}


def _prompt_name(name):
    words = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    return _PROMPT_NAME.search(words) is not None


def _template_path(path):
    location = PurePosixPath(path)
    return location.suffix.lower() == ".prompt" or (
        location.suffix.lower() in _TEMPLATE_SUFFIXES
        and (any(part.lower() in _PROMPT_DIRECTORIES for part in location.parts[:-1])
             or _prompt_name(location.stem.replace("-", "_")))
    )


def _request_chain(chain):
    pieces = tuple(chain.split("."))
    return any(pieces[-len(suffix):] == suffix for suffix in _REQUEST_SUFFIXES)


class _Discovery:
    def __init__(self, sources):
        self.sources = sources
        self.findings = []
        self.gaps = []

    def candidate(self, source, kind, reason):
        self.findings.append({"source": source, "kind": kind, "status": "candidate", "reason": reason})

    def bound(self, source, call, role, kind, reason):
        self.findings.append({
            "source": source, "call": call, "role": role, "kind": kind,
            "status": "statically_bound", "reason": reason,
        })

    def gap(self, source, kind, reason):
        self.gaps.append({"source": source, "kind": kind, "reason": reason})

    def unresolved(self, source, kind="unresolved_instruction"):
        self.gap(source, kind, "Provide the source of this computed instruction value or a sanitized request trace.")

    def local_template(self, path, reference):
        if not reference or "\\" in reference or PurePosixPath(reference).is_absolute():
            return None
        resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), reference))
        if resolved in {".", ".."} or resolved.startswith("../") or resolved not in self.sources:
            return None
        text = self.sources[resolved]
        return _locator(resolved, 1, len(text.splitlines())) if text.strip() else None

    def result(self):
        def key(item):
            source = item["source"]
            call = item.get("call", {})
            return (source["path"], source["start_line"], source["end_line"], item["kind"],
                    call.get("path", ""), call.get("start_line", 0), call.get("end_line", 0),
                    item.get("role", ""), item.get("status", ""), item["reason"])

        bound_sources = defaultdict(list)
        for item in self.findings:
            if item["status"] == "statically_bound":
                bound_sources[item["source"]["path"]].append(item["source"])

        def covered(item):
            source = item["source"]
            return item["status"] == "candidate" and any(
                binding["start_line"] <= source["start_line"] and source["end_line"] <= binding["end_line"]
                for binding in bound_sources[source["path"]]
            )

        findings = {key(item): item for item in self.findings if not covered(item)}
        gaps = {key(item): item for item in self.gaps}
        return {"findings": [findings[index] for index in sorted(findings)],
                "gaps": [gaps[index] for index in sorted(gaps)]}


def _py_chain(node):
    names = []
    while isinstance(node, ast.Attribute):
        names.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        names.append(node.id)
    return ".".join(reversed(names))


def _py_string(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _py_fields(node):
    if isinstance(node, ast.Dict):
        if any(field is None for field in node.keys):
            return {}
        return {key: value for field, value in zip(node.keys, node.values)
                if (key := _py_string(field)) is not None}
    if isinstance(node, ast.Call):
        return {kw.arg: kw.value for kw in node.keywords if kw.arg is not None}
    return {}


_PY_SCOPES = (
    ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.GeneratorExp,
    ast.ListComp, ast.SetComp, ast.DictComp, ast.Module,
)


class _Python:
    def __init__(self, discovery, path, tree):
        self.discovery = discovery
        self.path = path
        self.tree = tree
        self.parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        self.writes = defaultdict(list)
        self.agent_constructors = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "agents" and not node.level:
                self.agent_constructors.update(alias.asname or alias.name for alias in node.names if alias.name == "Agent")
            if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                self.writes[self.scope(node), node.id].append(node)
            if isinstance(node, ast.arg):
                self.writes[self.scope(node), node.arg].append(node)
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    self.writes[self.scope(node), alias.asname or alias.name.split(".")[0]].append(alias)
            if isinstance(node, ast.Subscript) and isinstance(node.ctx, (ast.Store, ast.Del)):
                if isinstance(node.value, ast.Name):
                    self.writes[self.scope(node), node.value.id].append(node)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if isinstance(node.func.value, ast.Name) and node.func.attr in {
                    "append", "extend", "insert", "update", "clear", "remove", "pop", "setdefault",
                }:
                    self.writes[self.scope(node), node.func.value.id].append(node)

    def loc(self, node):
        return _locator(self.path, node.lineno, node.end_lineno)

    def scope(self, node):
        while node is not self.tree:
            node = self.parents[node]
            if isinstance(node, _PY_SCOPES):
                break
        return node

    def resolve(self, expr):
        for _ in range(8):
            if not isinstance(expr, ast.Name):
                break
            scope = self.scope(expr)
            writes = self.writes.get((scope, expr.id), self.writes.get((self.tree, expr.id), []))
            if len(writes) != 1:
                break
            target = writes[0]
            statement = self.parents[target]
            if not isinstance(statement, (ast.Assign, ast.AnnAssign)) or statement.lineno >= expr.lineno:
                break
            if self.parents[statement] is not self.scope(target) or statement.value is None:
                break
            expr = statement.value
        return expr

    def anchored_path(self, expr):
        def file_path(call):
            return (isinstance(call, ast.Call) and _py_chain(call.func).split(".")[-1] == "Path"
                    and len(call.args) == 1 and isinstance(call.args[0], ast.Name) and call.args[0].id == "__file__")

        if isinstance(expr, ast.Attribute) and expr.attr == "parent" and file_path(expr.value):
            return "."
        if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Div):
            base = self.anchored_path(expr.left)
            name = _py_string(expr.right)
            if base is not None and name is not None:
                return posixpath.join(base, name)
        if (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and expr.func.attr == "with_name"
                and file_path(expr.func.value) and len(expr.args) == 1 and not expr.keywords):
            return _py_string(expr.args[0])
        return None

    def instruction(self, expression, request, role, kind="model_instruction"):
        value = self.resolve(expression)
        if _py_string(value) is not None or isinstance(value, ast.JoinedStr):
            self.discovery.bound(self.loc(value), request, role, kind,
                                 "Source text feeds an instruction field of the model request.")
            if isinstance(value, ast.JoinedStr) and any(isinstance(part, ast.FormattedValue) for part in value.values):
                self.discovery.gap(self.loc(value), "dynamic_instruction",
                                   "The template interpolates values that static inspection cannot verify.")
            return
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == "read_text":
            reference = self.anchored_path(self.resolve(value.func.value))
            if reference is not None:
                local = self.discovery.local_template(self.path, reference)
                if local is not None:
                    self.discovery.bound(local, request, role, kind,
                                         "A file read anchored to the application source feeds this request field.")
                else:
                    self.discovery.gap(self.loc(value), "unavailable_template",
                                       "The referenced template is outside the available scope or unreadable.")
                return
        if isinstance(value, (ast.List, ast.Tuple)):
            for entry in value.elts:
                text = _py_fields(self.resolve(entry)).get("text")
                if text is None:
                    self.unresolved(entry)
                else:
                    self.instruction(text, request, role, kind)
            return
        self.unresolved(value)

    def unresolved(self, value):
        kind = "conditional_instruction" if isinstance(value, ast.IfExp) else "unresolved_instruction"
        self.discovery.unresolved(self.loc(value), kind)

    def messages(self, expression, request, *, allow_plain_input=False):
        value = self.resolve(expression)
        if not isinstance(value, (ast.List, ast.Tuple)):
            if not allow_plain_input:
                self.unresolved(value)
            return
        for entry in value.elts:
            fields = _py_fields(self.resolve(entry))
            role = _py_string(self.resolve(fields.get("role")))
            if role in _INSTRUCTION_ROLES:
                if (text := fields.get("content")) is not None:
                    self.instruction(text, request, role)
                else:
                    self.unresolved(entry)
            elif not fields or ("role" in fields and role not in _DATA_ROLES):
                self.unresolved(entry)

    def tools(self, expression, request):
        value = self.resolve(expression)
        if not isinstance(value, (ast.List, ast.Tuple)):
            self.unresolved(value)
            return
        for entry in value.elts:
            fields = _py_fields(self.resolve(entry))
            function = fields.get("function")
            if function is not None:
                fields = _py_fields(self.resolve(function))
            if (description := fields.get("description")) is not None:
                self.instruction(description, request, "tool", "tool_description")
            elif not fields:
                self.unresolved(entry)

    def scan(self):
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                names = node.targets if isinstance(node, ast.Assign) else [node.target]
                if any(isinstance(target, ast.Name) and _prompt_name(target.id) for target in names):
                    self.discovery.candidate(self.loc(node.value), "instruction_candidate",
                                             "A source assignment uses an instruction-like name.")
            if not isinstance(node, ast.Call):
                continue
            chain = _py_chain(node.func)
            if not (_request_chain(chain) or chain in self.agent_constructors):
                continue
            request = self.loc(node)
            fields = _py_fields(node)
            if (config := fields.get("config")) is not None:
                fields = _py_fields(self.resolve(config)) | fields
            if chain.endswith("responses.create") and "prompt" in fields:
                self.discovery.gap(self.loc(fields["prompt"]), "remote_instruction",
                                   "The request refers to a provider-managed prompt. Verify the selected source and version.")
            for field, role in _DIRECT_FIELDS.items():
                if field in fields:
                    self.instruction(fields[field], request, role)
            for field in ("messages", "input"):
                if field in fields:
                    self.messages(fields[field], request, allow_plain_input=field == "input")
            if "tools" in fields:
                self.tools(fields["tools"], request)
            for kw in node.keywords:
                if kw.arg is None:
                    self.unresolved(kw.value)


class _Token(NamedTuple):
    text: str
    kind: str
    line: int
    end_line: int


_JS_LEXER = re.compile(
    r"(?P<space>\s+)|(?P<comment>//[^\n]*|/\*[\s\S]*?(?:\*/|$))"
    r"|(?P<string>\"(?:\\[\s\S]|[^\"\\\r\n])*\"|'(?:\\[\s\S]|[^'\\\r\n])*')"
    r"|(?P<template>\x60(?:\\[\s\S]|[^\x60\\])*\x60)"
    r"|(?P<name>[A-Za-z_$][\w$]*)|(?P<punct>=>|===|==|!=|\?\.|\.\.\.|.)",
)
_JS_REGEX = re.compile(r"/(?:\\.|\[(?:\\.|[^\]\\\r\n])*\]|[^/\\[\r\n])+/[a-z]*")
_JS_REGEX_AFTER = {"=", "(", "[", "{", ":", ",", ";", "return", "=>", "!", "?"}
_JS_DECLARATION = {"const", "let", "var"}
_BRACKETS = {"(": ")", "[": "]", "{": "}"}
_JS_INTERPOLATION = "$" + "{"


def _js_tokens(text):
    tokens = []
    offset = 0
    line = 1
    while offset < len(text):
        match = _JS_LEXER.match(text, offset)
        kind, word = match.lastgroup, match[0]
        if word == "/" and (not tokens or tokens[-1].text in _JS_REGEX_AFTER):
            regex = _JS_REGEX.match(text, offset)
            if regex is not None:
                kind, word = "regex", regex[0]
        if kind == "punct" and word in {"'", '"', "\x60"}:
            raise ValueError("unterminated string")
        end_line = line + word.count("\n")
        if kind not in {"space", "comment"}:
            tokens.append(_Token(word, kind, line, end_line))
        if len(tokens) > _MAX_JS_TOKENS:
            raise ValueError("token limit")
        line, offset = end_line, offset + len(word)
    return tokens


class _JavaScript:
    def __init__(self, discovery, path, tokens):
        self.discovery = discovery
        self.path = path
        self.tokens = tokens
        self.ends = {}
        self.scopes = []
        self.declarations = defaultdict(list)
        brackets = []
        braces = []
        for index, token in enumerate(tokens):
            self.scopes.append(braces[-1] if braces else None)
            if token.kind != "punct":
                continue
            if token.text in _BRACKETS:
                brackets.append(index)
                if token.text == "{":
                    braces.append(index)
            elif token.text in _BRACKETS.values():
                if not brackets or _BRACKETS[tokens[brackets[-1]].text] != token.text:
                    raise ValueError("unmatched delimiter")
                opening = brackets.pop()
                self.ends[opening] = index
                if token.text == "}":
                    braces.pop()
        if brackets:
            raise ValueError("unmatched delimiter")
        for index in range(len(tokens) - 2):
            word, name = tokens[index:index + 2]
            if word.text in _JS_DECLARATION and name.kind == "name":
                start = index + 3
                value = (start, self.expression_end(start)) if tokens[index + 2].text == "=" else None
                self.declarations[self.scopes[index], name.text].append((index, word.text, value))

    def loc(self, start, end):
        return _locator(self.path, self.tokens[start].line, self.tokens[end - 1].end_line)

    def expression_end(self, start):
        index = start
        while index < len(self.tokens):
            token = self.tokens[index]
            if token.text in {";", ",", ")", "]", "}"}:
                break
            if index > start and token.line > self.tokens[index - 1].end_line:
                if token.kind == "name" and self.tokens[index - 1].text not in {
                    "?", ":", "||", "&&", "??", "+", "=", "await", "new", ".", "?.",
                }:
                    break
            index = self.ends.get(index, index) + 1
        return index

    def chunks(self, start, end):
        index = start
        while index < end:
            if self.tokens[index].text == ",":
                if start < index:
                    yield start, index
                start = index + 1
            index = self.ends.get(index, index) + 1
        if start < end:
            yield start, end

    def resolve(self, span, call):
        for _ in range(8):
            start, end = span
            if end != start + 1 or self.tokens[start].kind != "name":
                break
            declarations = self.declarations.get((self.scopes[call], self.tokens[start].text), [])
            if len(declarations) != 1:
                break
            index, kind, value = declarations[0]
            if kind != "const" or index >= start or value is None or value[0] >= value[1]:
                break
            span = value
        return span

    def fields(self, span):
        start, end = span
        if start >= end or self.tokens[start].text != "{" or self.ends.get(start) != end - 1:
            return {}
        values = {}
        for key, stop in self.chunks(start + 1, end - 1):
            if self.tokens[key].text == "...":
                return {}
            if stop > key + 2 and self.tokens[key + 1].text == ":":
                field = self.tokens[key]
                if field.kind in {"name", "string"}:
                    name = field.text if field.kind == "name" else field.text[1:-1]
                    values[name] = (key + 2, stop)
            elif stop == key + 1 and self.tokens[key].kind == "name":
                values[self.tokens[key].text] = (key, stop)
        return values

    def chain(self, index):
        pieces = [self.tokens[index].text]
        while index >= 2 and self.tokens[index - 1].text in {".", "?."} and self.tokens[index - 2].kind == "name":
            index -= 2
            pieces.append(self.tokens[index].text)
        return ".".join(reversed(pieces)), index

    def text(self, span):
        start, end = span
        if end == start + 1 and self.tokens[start].kind in {"string", "template"}:
            return self.tokens[start].text[1:-1]
        return None

    def entries(self, span):
        start, end = span
        if start < end and self.tokens[start].text == "[" and self.ends.get(start) == end - 1:
            return list(self.chunks(start + 1, end - 1))
        return None

    def local_read(self, span):
        start, end = span
        index = start
        while index < end and self.tokens[index].text != "(":
            index += 1
        if index == start or self.tokens[index - 1].text not in {"readFileSync", "readFile"}:
            return None
        if self.ends.get(index) != end - 1:
            return None
        if [token.text for token in self.tokens[index + 1:index + 4]] != ["new", "URL", "("]:
            return None
        close = self.ends.get(index + 3)
        args = list(self.chunks(index + 4, close)) if close is not None else []
        if len(args) != 2:
            return None
        first, second = args
        if [token.text for token in self.tokens[slice(*second)]] != ["import", ".", "meta", ".", "url"]:
            return None
        ref = self.text(first)
        return ref if ref and ref.startswith(("./", "../")) and _JS_INTERPOLATION not in ref else None

    def instruction(self, expression, call, request, role, kind="model_instruction"):
        value = self.resolve(expression, call)
        if self.text(value) is not None:
            self.discovery.bound(self.loc(*value), request, role, kind,
                                 "Source text feeds an instruction field of the model request.")
            token = self.tokens[value[0]]
            if token.kind == "template" and _JS_INTERPOLATION in token.text:
                self.discovery.gap(self.loc(*value), "dynamic_instruction",
                                   "The template interpolates values that static inspection cannot verify.")
            return
        if (reference := self.local_read(value)) is not None:
            local = self.discovery.local_template(self.path, reference)
            if local is not None:
                self.discovery.bound(local, request, role, kind,
                                     "A file read anchored to the application source feeds this request field.")
            else:
                self.discovery.gap(self.loc(*value), "unavailable_template",
                                   "The referenced template is outside the available scope or unreadable.")
            return
        if (entries := self.entries(value)) is not None:
            for entry in entries:
                if (text := self.fields(self.resolve(entry, call)).get("text")) is None:
                    self.unresolved(entry)
                else:
                    self.instruction(text, call, request, role, kind)
            return
        self.unresolved(value)

    def unresolved(self, span):
        if span[0] < span[1]:
            conditional = any(token.text == "?" for token in self.tokens[slice(*span)])
            kind = "conditional_instruction" if conditional else "unresolved_instruction"
            self.discovery.unresolved(self.loc(*span), kind)

    def messages(self, expression, call, request, *, allow_plain_input=False):
        value = self.resolve(expression, call)
        entries = self.entries(value)
        if entries is None:
            if not allow_plain_input:
                self.unresolved(value)
            return
        for entry in entries:
            fields = self.fields(self.resolve(entry, call))
            role_span = fields.get("role")
            role = self.text(self.resolve(role_span, call)) if role_span is not None else None
            if role in _INSTRUCTION_ROLES:
                if (text := fields.get("content")) is not None:
                    self.instruction(text, call, request, role)
                else:
                    self.unresolved(entry)
            elif not fields or ("role" in fields and role not in _DATA_ROLES):
                self.unresolved(entry)

    def tools(self, expression, call, request):
        value = self.resolve(expression, call)
        entries = self.entries(value)
        if entries is None:
            self.unresolved(value)
            return
        for entry in entries:
            fields = self.fields(self.resolve(entry, call))
            if (function := fields.get("function")) is not None:
                fields = self.fields(self.resolve(function, call))
            if (description := fields.get("description")) is not None:
                self.instruction(description, call, request, "tool", "tool_description")
            elif not fields:
                self.unresolved(entry)

    def scan(self):
        for (_, name), writes in self.declarations.items():
            if _prompt_name(name):
                for _, _, value in writes:
                    if value is not None and value[0] < value[1]:
                        self.discovery.candidate(self.loc(*value), "instruction_candidate",
                                                 "A source assignment uses an instruction-like name.")
        for opening, closing in sorted(self.ends.items()):
            if opening == 0 or self.tokens[opening].text != "(" or self.tokens[opening - 1].kind != "name":
                continue
            chain, call = self.chain(opening - 1)
            if not _request_chain(chain):
                continue
            args = list(self.chunks(opening + 1, closing))
            if not args:
                continue
            request = self.loc(call, closing + 1)
            options = self.resolve(args[0], call)
            fields = self.fields(options)
            if not fields:
                self.unresolved(options)
            if (config := fields.get("config")) is not None:
                fields = self.fields(self.resolve(config, call)) | fields
            if chain.endswith("responses.create") and "prompt" in fields:
                self.discovery.gap(self.loc(*fields["prompt"]), "remote_instruction",
                                   "The request refers to a provider-managed prompt. Verify the selected source and version.")
            for field, role in _DIRECT_FIELDS.items():
                if field in fields:
                    self.instruction(fields[field], call, request, role)
            for field in ("messages", "input"):
                if field in fields:
                    self.messages(fields[field], call, request, allow_plain_input=field == "input")
            if "tools" in fields:
                self.tools(fields["tools"], call, request)


def _config_field(name):
    words = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    return words.lower().replace("-", "_") in _CONFIG_FIELDS


def _json_candidates(discovery, path, text):
    parser = _JavaScript(discovery, path, _js_tokens(text))
    for start, closing in sorted(parser.ends.items()):
        if parser.tokens[start].text != "{":
            continue
        fields = parser.fields((start, closing + 1))
        role = fields.get("role")
        content = fields.get("content")
        if role is not None and content is not None and parser.text(role) in _INSTRUCTION_ROLES:
            discovery.candidate(parser.loc(*content), "instruction_config",
                                "Configuration defines an instruction message. Verify how the app loads it.")
        for name, value in fields.items():
            if _config_field(name) and (parser.text(value) or parser.entries(value)):
                discovery.candidate(parser.loc(*value), "instruction_config",
                                    "Configuration defines an instruction field. Verify how the app loads it.")


def _line_config_candidates(discovery, path, text, suffix):
    block_indent = None
    multiline_delimiter = None
    for number, line in enumerate(text.splitlines(), 1):
        if multiline_delimiter:
            if multiline_delimiter in line:
                multiline_delimiter = None
            continue
        if block_indent is not None:
            if not line.strip() or len(line) - len(line.lstrip()) > block_indent:
                continue
            block_indent = None
        match = _CONFIG_KEY.match(line)
        if match is None:
            continue
        indent, key, value = match.groups()
        if suffix == ".toml" and value.startswith(('"""', "'''")) and value[:3] not in value[3:]:
            multiline_delimiter = value[:3]
        if suffix != ".toml" and value.startswith(("|", ">")):
            block_indent = match.start("key") if "-" in line[:match.start("key")] else len(indent)
        role = value.partition("#")[0].strip().strip("'\"")
        if _config_field(key) or (key == "role" and role in _INSTRUCTION_ROLES):
            discovery.candidate(_locator(path, number), "instruction_config",
                                "Configuration defines a possible instruction. Verify how the app loads it.")


def discover_runtime(sources: dict[str, str]) -> dict:
    """Return conservative static findings and coverage gaps from a verified source snapshot."""
    discovery = _Discovery(sources)
    for path, text in sorted(sources.items()):
        suffix = PurePosixPath(path).suffix.lower()
        is_template = _template_path(path)
        if suffix not in _JS_SUFFIXES | _OTHER_SUFFIXES | _CONFIG_SUFFIXES | {".py"} and not is_template:
            continue
        if not text.strip():
            continue
        if len(text) > _MAX_SOURCE_CHARS:
            discovery.gap(_locator(path, 1), "scan_limit", "The source exceeds the static scanner's per-file size limit.")
            continue
        if is_template:
            discovery.candidate(_locator(path, 1, len(text.splitlines())), "prompt_asset",
                                "The path suggests a prompt asset. Verify its consumer and active scope.")
        try:
            if suffix == ".py":
                _Python(discovery, path, ast.parse(text)).scan()
            elif suffix in _JS_SUFFIXES:
                _JavaScript(discovery, path, _js_tokens(text)).scan()
            elif suffix in {".json", ".jsonc"}:
                _json_candidates(discovery, path, text)
            elif suffix in _CONFIG_SUFFIXES:
                _line_config_candidates(discovery, path, text, suffix)
            elif suffix in _OTHER_SUFFIXES:
                for number, line in enumerate(text.splitlines(), 1):
                    match = _GENERIC_ASSIGNMENT.match(line)
                    if match is not None and _prompt_name(match[1]):
                        discovery.candidate(_locator(path, number), "instruction_candidate",
                                            "A source assignment uses an instruction-like name. Verify its consumer.")
        except (SyntaxError, ValueError, RecursionError):
            discovery.gap(_locator(path, 1), "unsupported_source",
                          "This file could not be processed by the bounded static scanner.")
    return discovery.result()
