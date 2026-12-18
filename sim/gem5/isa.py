# sim/gem5/isa.py
# Target-specific parts of the gem5 ISA description around the generated
# instructions

from dataclasses import dataclass, field
from typing import List


@dataclass(frozen=True)
class Gem5ISADescCtx:
    # Namespace of the description
    namespace: str
    # Base class of the generated StaticInst classes
    base_class: str
    # Directory of the generated C++ sources (decoder, base operations) in gem5,
    # as they are included
    include_dir: str
    # gem5 ISA description files, relative to the generated main.isa: included
    # before and after the namespace statement
    global_includes: List[str] = field(default_factory=list)
    ns_includes: List[str] = field(default_factory=list)
