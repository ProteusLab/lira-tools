"""Structure checks for native YAML and a JSON schema for fragments."""

from dataclasses import fields, is_dataclass
from inspect import Parameter, signature
from types import UnionType
from typing import ClassVar, Union, get_args, get_origin, get_type_hints

from lira.arch import Arch, Instruction, Operation, Snippet
from lira.ir import StatementSeq

MAX_HELPERS = 128


class NativeSchemaError(ValueError):
    """A native YAML error with a document-relative property path."""

    def __init__(self, location: str, message: str):
        super().__init__(message)
        self.location = location


def _check_structure(data: dict, root: dict, definitions: dict, location: str) -> None:
    def check(value, spec, path):
        if "$ref" in spec:
            spec = definitions[spec["$ref"].rsplit("/", 1)[1]]
        if "anyOf" in spec:
            for choice in spec["anyOf"]:
                try:
                    check(value, choice, path)
                    return
                except NativeSchemaError:
                    pass
            raise NativeSchemaError(
                path, "Value does not match any allowed serialization type"
            )
        kind = spec.get("type")
        valid = {
            "object": isinstance(value, dict),
            "array": isinstance(value, list),
            "string": isinstance(value, str),
            "integer": type(value) is int,
            "number": type(value) in (int, float),
            "boolean": type(value) is bool,
            "null": value is None,
        }
        if kind in valid and not valid[kind]:
            raise NativeSchemaError(path, f"Expected {kind}")
        if kind == "object":
            properties = spec.get("properties", {})
            for key in value:
                if not isinstance(key, str) or key not in properties:
                    raise NativeSchemaError(
                        f"{path}.{key}",
                        f"Unknown property {key!r}. Allowed properties: {', '.join(properties)}.",
                    )
            for key in spec.get("required", []):
                if key not in value:
                    raise NativeSchemaError(
                        f"{path}.{key}", "Required property is missing"
                    )
            for key, child in value.items():
                check(child, properties[key], f"{path}.{key}")
        elif kind == "array":
            if len(value) < spec.get("minItems", 0):
                raise NativeSchemaError(
                    path, f"Expected at least {spec['minItems']} elements"
                )
            if "maxItems" in spec and len(value) > spec["maxItems"]:
                raise NativeSchemaError(
                    path, f"Expected at most {spec['maxItems']} elements"
                )
            for n, child in enumerate(value):
                check(child, spec["items"], f"{path}[{n}]")

    check(data, root, location)


def check_arch_structure(data: dict) -> None:
    definitions = {}
    root = _schema(Arch, definitions)
    # A lookup operation supplies the width for validating the table's raw values.
    definitions["TableInt"]["properties"]["values"]["items"] = {
        "anyOf": [{"type": kind} for kind in ("number", "boolean", "string", "null")]
    }
    try:
        _check_structure(data, root, definitions, "architecture")
    except NativeSchemaError as exc:
        raise NativeSchemaError(
            exc.location, f"invalid architecture at {exc.location}: {exc}"
        ) from exc


def check_fragment_structure(data: dict) -> None:
    """Check serialization shape while leaving numeric limits to model validation."""
    root = fragment_schema()
    _check_structure(data, root, root["$defs"], "fragment")


def _schema(annotation, definitions: dict) -> dict:
    if annotation is StatementSeq:
        return {
            "type": "string",
            "description": "Native statements; see grammar.statement.",
        }
    if annotation in (str, int, bool, type(None)):
        return {
            "type": {
                str: "string",
                int: "integer",
                bool: "boolean",
                type(None): "null",
            }[annotation]
        }
    origin = get_origin(annotation)
    if origin is list:
        return {"type": "array", "items": _schema(get_args(annotation)[0], definitions)}
    if origin in (Union, UnionType):
        return {"anyOf": [_schema(arg, definitions) for arg in get_args(annotation)]}
    if is_dataclass(annotation):
        name = annotation.__name__
        if name not in definitions:
            hints = get_type_hints(annotation)
            parameters = signature(annotation).parameters
            names = [
                f.name
                for f in fields(annotation)
                if get_origin(hints[f.name]) is not ClassVar
            ]
            definitions[name] = {
                "type": "object",
                "additionalProperties": False,
                "properties": {key: _schema(hints[key], definitions) for key in names},
                "required": [
                    key for key in names if parameters[key].default is Parameter.empty
                ],
            }
        return {"$ref": f"#/$defs/{name}"}
    raise TypeError(f"unsupported native schema field {annotation}")


def fragment_schema() -> dict:
    definitions = {}
    result = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "additionalProperties": False,
        "required": ["instructions"],
        "properties": {
            "instructions": {
                "type": "array",
                "minItems": 1,
                "maxItems": 1,
                "items": _schema(Instruction, definitions),
            },
            "snippets": {
                "type": "array",
                "maxItems": MAX_HELPERS,
                "items": _schema(Snippet, definitions),
            },
            "operations": {
                "type": "array",
                "maxItems": MAX_HELPERS,
                "items": _schema(Operation, definitions),
            },
        },
        "$defs": definitions,
    }
    definitions["Instruction"]["properties"]["operand_sizes"]["items"].update(
        minimum=1, maximum=32
    )
    definitions["InstructionEncoding"]["properties"]["encoded_size"]["const"] = 32
    return result
