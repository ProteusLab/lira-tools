"""Package exact topics and the base from an audited local LIRA checkout.

Usage: python tools/sync_lira_resources.py /path/to/LIRA
The IR dependency stays pinned; this copies generated content, not IR code.
"""

import argparse
import gzip
import hashlib
from importlib.machinery import PathFinder
from importlib.util import module_from_spec
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    args = parser.parse_args()
    checkout = args.checkout.resolve()
    provider = checkout / "python/lira"
    spec = PathFinder.find_spec("lira.operation_docs", [str(provider)])
    if spec is None or spec.loader is None:
        parser.error(f"{checkout} does not contain the LIRA operation_docs provider")

    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    import lira

    from utils.adl.documentation import adapt_topics

    # Load the provider against the installed pinned IR. Its mechanical source
    # hashes must match before any generated topic can be shipped.
    lira.__path__.append(str(provider))
    operation_docs = module_from_spec(spec)
    spec.loader.exec_module(operation_docs)
    operation_docs.resource = lambda name: (
        provider / "_operation_docs" / name
    ).read_text(encoding="utf-8")
    operation_docs.check_sources()
    metadata = operation_docs.source_metadata()
    revision = metadata["source_revision"]
    sources = {}
    for path, source in metadata["sources"].items():
        data = subprocess.check_output(
            ["git", "-C", str(checkout), "show", f"{revision}:{path}"]
        )
        if hashlib.sha256(data).hexdigest() != source["sha256"]:
            raise ValueError(f"{path} does not match the documentation source digest")
        sources[path] = data
    topics = adapt_topics(
        {topic: operation_docs.describe(topic) for topic in operation_docs.topics()}
    )
    text = json.dumps(topics, indent=2, ensure_ascii=False) + "\n"
    compressed = BytesIO()
    with gzip.GzipFile(fileobj=compressed, mode="wb", mtime=0) as stream:
        stream.write(sources["archs/aarch64/aarch64.yaml"])

    destination = root / "utils/adl/resources"
    destination.mkdir(exist_ok=True)
    (destination / "aarch64.yaml.gz").write_bytes(compressed.getvalue())
    (destination / "documentation.json").write_bytes(text.encode("utf-8"))


if __name__ == "__main__":
    main()
