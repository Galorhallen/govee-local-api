from importlib.metadata import PackageNotFoundError, version

from .controller import GoveeController
from .device import GoveeDevice
from .errors import GoveeError, GoveeNotConnectedError
from .light_capabilities import (
    DEFAULT_TEMPERATURE_RANGE,
    GoveeLightCapabilities,
    GoveeLightFeatures,
    GoveeTemperatureRange,
)

__all__ = [
    "DEFAULT_TEMPERATURE_RANGE",
    "GoveeController",
    "GoveeDevice",
    "GoveeError",
    "GoveeLightCapabilities",
    "GoveeLightFeatures",
    "GoveeNotConnectedError",
    "GoveeTemperatureRange",
]

try:
    __version__ = version("govee-local-api")
except PackageNotFoundError:  # imported from a source tree without being installed
    __version__ = "0.0.0"
