"""Build native encoder and decoder snippets from ordered operand fields."""

from collections.abc import Collection
from io import StringIO

from lira.arch import Arch, InstructionEncoding, Operation, Snippet
from lira.arch_ser_yaml import to_serializable
from lira.ir_builder import InstructionBuilder, SnippetBuilder
from ruamel.yaml import YAML

from .native_adl import Reservation


def _fields(fixed: Reservation, operands: list[dict]) -> list[tuple[str, int, int]]:
    layout = []
    occupied = fixed.mask
    names = set()
    for field in operands:
        name, lsb, width = field["name"], field["lsb"], field["width"]
        if not isinstance(name, str) or not name or name in names:
            raise ValueError("each operand needs a distinct nonempty name")
        if (
            type(lsb) is not int
            or type(width) is not int
            or not (0 <= lsb < lsb + width <= fixed.width)
        ):
            raise ValueError(
                f"{name}: field exceeds {fixed.width}-bit word or is empty"
            )
        bits = ((1 << width) - 1) << lsb
        if bits & occupied:
            raise ValueError(
                f"{name}: field overlaps occupied bits {bits & occupied:#010x}"
            )
        names.add(name)
        occupied |= bits
        layout.append((name, lsb, width))
    missing = ((1 << fixed.width) - 1) ^ occupied
    if missing:
        raise ValueError(f"uncovered instruction bits {missing:#010x}")
    return layout


def build_encoding_helpers(
    fixed: Reservation,
    operands: list[dict],
    existing_snippets: Collection[str] = (),
    existing_operations: Collection[str] = (),
) -> tuple[InstructionEncoding, list[Snippet], list[Operation]]:
    """Build a native encoding in operand order, reusing definitions by name."""
    fixed = Reservation.parse(fixed.wire())
    fields = _fields(fixed, operands)
    decoder_names = [f"decode_field_{lsb}_{width}" for _, lsb, width in fields]
    encoder_name = "encode_" + (
        "_".join(f"{lsb}w{width}" for _, lsb, width in fields) or "none"
    )
    builders = []
    for decoder, (_, lsb, width) in zip(decoder_names, fields):
        if decoder in existing_snippets:
            continue
        builder = SnippetBuilder(decoder)
        word = builder.input(0, 32)
        if lsb:
            word = builder.lsr(word, builder.const(lsb, 32))
        builder.output(builder.extract_low(word, width), 0)
        builders.append(builder)

    if encoder_name not in existing_snippets:
        builder = SnippetBuilder(encoder_name)
        word = builder.dyn_const("enc_base", 32)
        for i, (_, lsb, width) in enumerate(fields):
            field = builder.extend_zero(builder.input(i, width), 32)
            if lsb:
                field = builder.lsl(field, builder.const(lsb, 32))
            word = builder.orr(word, field)
        builder.output(word, 0)
        builders.append(builder)

    encoding = InstructionEncoding(
        encoded_size=32,
        const_encoding_part=fixed.value,
        const_mask=fixed.mask,
        decode=decoder_names,
        encode=encoder_name,
        constraint_decode="",
        constraint_encode="",
    )
    operations = {
        name: op
        for builder in builders
        for name, op in builder.operations_map.items()
        if name not in existing_operations
    }
    return (
        encoding,
        [builder.build() for builder in builders],
        list(operations.values()),
    )


def encoding_fragment(
    arch: Arch, instruction: str, fixed: Reservation, operands: list[dict]
) -> str:
    """Render an editable instruction and its new definitions as native YAML."""
    encoding, snippets, operations = build_encoding_helpers(
        fixed,
        operands,
        {snippet.name for snippet in arch.snippets},
        {op.name for op in arch.operations},
    )
    row = InstructionBuilder(
        instruction,
        [field["width"] for field in operands],
        [field["name"] for field in operands],
        encoding,
    ).build()
    data = {"instructions": [to_serializable(row)]}
    if snippets:
        data["snippets"] = [to_serializable(snippet) for snippet in snippets]
    if operations:
        data["operations"] = [to_serializable(op) for op in operations]
    out = StringIO()
    YAML().dump(data, out)
    return out.getvalue()
