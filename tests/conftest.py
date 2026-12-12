import pathlib

import custom_components

# The test plugin ships its own custom_components package; add ours next to it.
custom_components.__path__.append(str(pathlib.Path(__file__).parent.parent / "custom_components"))
