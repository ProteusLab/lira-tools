# cpp/target/A64/interfaces.py

from lib.interface import Interface, interface_serves


@interface_serves("IsFeatureImplemented")
@interface_serves("EndOfDecode")
class Stub(Interface):
    def __call__(self, inputs, out=None):
        args = ", ".join(str(i) for i in inputs)
        if out is not None:
            return f"{out} = 1; // {self.name}({args}) stub"
        return f"// {self.name}({args}) stub"
