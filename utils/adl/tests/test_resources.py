from hashlib import sha256
from gzip import decompress
from importlib.resources import files

from utils.adl import documentation
from utils.adl.native_adl import SUPPORTED_OPS


def test_pinned_base_and_operation_topics_are_present():
    resources = files("utils.adl").joinpath("resources")
    base = decompress(resources.joinpath("aarch64.yaml.gz").read_bytes())
    digest = sha256(base).hexdigest()
    assert digest == "b223ede2269dd2b197b31b5c990a381403a53bf5498efd796e8e33cf264ba7ab"
    topics = documentation.topics()
    assert {
        topic.removeprefix("operations.")
        for topic in topics
        if topic.startswith("operations.")
    } == SUPPORTED_OPS
    source_hashes = documentation.describe("operations.add")["source_hashes"]
    assert source_hashes["archs/aarch64/aarch64.yaml"] == digest
    for name in ("ir_ops.py", "ir_ser_txt.py"):
        source = files("lira").joinpath(name).read_bytes()
        assert sha256(source).hexdigest() == source_hashes[f"python/lira/{name}"]
