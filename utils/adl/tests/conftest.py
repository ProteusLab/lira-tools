from io import StringIO

import pytest
from ruamel.yaml import YAML


@pytest.fixture
def to_yaml():
    def render(data):
        stream = StringIO()
        YAML().dump(data, stream)
        return stream.getvalue()

    return render


@pytest.fixture
def base_data():
    return {
        "name": "Test",
        "attributes": [],
        "register_files": [
            {
                "name": name,
                "attributes": [],
                "reg_size": {"lanes_base": width, "lanes_mult": None},
                "regs": [{"name": "r0", "attributes": []}],
            }
            for name, width in [("X", 64), ("W", 32)]
        ],
        "system_registers": [],
        "environment_functions": [],
        "tables_int": [],
        "operations": [],
        "snippets": [],
        "instructions": [],
    }


@pytest.fixture
def fragment_data():
    return {
        "instructions": [
            {
                "name": "FIXED",
                "attributes": [],
                "operand_names": [],
                "operand_sizes": [],
                "encoding": {
                    "encoded_size": 32,
                    "const_mask": 0xFFFFFFFF,
                    "const_encoding_part": 4,
                    "decode": [],
                    "encode": "encode_none",
                    "constraint_decode": "",
                    "constraint_encode": "",
                },
                "semantic": "",
            }
        ],
        "snippets": [
            {
                "name": "encode_none",
                "seq": "1 32 word = dyn_const enc_base;\n1 = output 0 word;",
            }
        ],
    }
