# Govee Local API

[![Upload Python Package](https://github.com/Galorhallen/govee-local-api/actions/workflows/deploy.yml/badge.svg?event=release)](https://github.com/Galorhallen/govee-local-api/actions/workflows/deploy.yml)

Please note that scene and segment support is still **very** experimental.

See [SUPPORTED_DEVICES.md](SUPPORTED_DEVICES.md) for the full list of known device models and their capabilities.

# Requirements

- Python >= 3.11
- Govee Local API enabled. Refer to https://app-h5.govee.com/user-manual/wlan-guide

# Installation

From your terminal, run

    pip install govee-local-api

or

    python3 -m pip install govee-local-api

The package ships type information (`py.typed`, PEP 561) and is checked with `mypy --strict`.

# Usage

## Basic Usage

```python
import asyncio
from govee_local_api import GoveeController

async def main():
    # Simple single-interface setup
    controller = GoveeController()

    # Discover devices
    devices = await controller.scan_devices()

    # Control a device
    if devices:
        device = devices[0]
        await device.turn_on()
        await device.set_brightness(80)
        await device.set_color(255, 0, 0)  # Red

asyncio.run(main())
```

## Multi-Interface Setup

For complex network environments with multiple interfaces:

```python
# Multiple listening addresses (basic)
controller = GoveeController(
    listening_addresses=["192.168.1.100", "10.0.0.100", "172.16.1.100"]
)
```

### Tolerating a failed bind (`require_all=False`)

By default `start()` requires every configured address to bind; a single failure
(`EADDRNOTAVAIL` for a stale address, `EADDRINUSE`, an interface that went down)
closes any endpoint already opened and re-raises, so the controller is left unbound.

Since 3.1.0 you can opt in to keeping whatever binds successfully:

```python
controller = GoveeController(
    listening_addresses=["192.168.1.100/24", "10.0.0.100/8", "172.16.1.100/16"]
)
await controller.start(require_all=False)

for address, error in controller.bind_failures:
    logging.warning("Not listening on %s: %s", address, error)
print("Live on", controller.listening_addresses)
```

- `start()` raises only if **no** address binds. The raised exception is the original
  `OSError` (errno preserved; an `EADDRINUSE` is preferred when several differ), never a
  wrapper type, so `errno`-based handling keeps working.
- `bind_failures` lists `(address, OSError)` pairs for the most recent `start()` only and is
  reset on every call. Partial success is also logged at `warning` level.
- The configured address set is never pruned: a later `start()` retries every address, and
  `rebind_failed()` (below) retries only the missing ones without restarting.

#### Recovering interfaces that come back (`rebind_failed()`)

To pick up an adapter that was down at startup (or an endpoint that later closed unexpectedly)
without tearing down the live endpoints or losing the discovered devices, call
`rebind_failed()` — e.g. on a timer or a network-change event:

```python
recovered = await controller.rebind_failed()
if recovered:
    print("Back on", recovered)
for address, error in controller.bind_failures:
    logging.warning("Still not listening on %s: %s", address, error)
```

- Only the configured addresses that are not currently live are retried; live endpoints are
  untouched and a recovered address returns to its configured position.
- It never raises for a bind failure: addresses that still fail stay in `bind_failures` with
  the fresh error, and the addresses that came back are removed from it. It returns the list
  of addresses bound by that call.
- A successful rebind sends a discovery burst right away (when discovery is enabled) so
  devices on the recovered interface show up without waiting for the next tick.
- It requires a running controller (`start()` succeeded and `cleanup()` was not called);
  otherwise it raises `RuntimeError` — use `start()` in that case.

## Network Mask Configuration

For precise subnet-aware device routing (recommended for enterprise/VLAN environments), embed the network mask directly in the address using CIDR or netmask notation:

```python
# Precise subnet matching with embedded network masks
controller = GoveeController(
    listening_addresses=[
        "192.168.1.100/24",             # Main LAN (CIDR)
        "192.168.10.100/255.255.255.0", # IoT VLAN (dotted netmask)
        "10.0.0.100/8"                  # Management network
    ]
)
```

### Supported Network Mask Formats

- **CIDR Notation**: `192.168.1.100/24`, `10.0.0.100/8`, etc.
- **Dotted Decimal**: `192.168.1.100/255.255.255.0`, etc.
- **No mask**: `192.168.1.100` (uses heuristic subnet matching)
- **Wildcard**: `0.0.0.0` (listens on all interfaces, no subnet matching)

## Advanced Features

### Device Discovery and Control

```python
async def discover_and_control():
    controller = GoveeController(
        listening_addresses=["192.168.1.100/24", "192.168.10.100/24"]
    )

    # Scan for devices across all networks
    devices = await controller.scan_devices()

    # Filter devices by network
    main_lan_devices = [d for d in devices if d.ip.startswith("192.168.1.")]
    iot_vlan_devices = [d for d in devices if d.ip.startswith("192.168.10.")]

    # Control devices on specific networks
    for device in main_lan_devices:
        await device.turn_on()
        await device.set_brightness(50)

    for device in iot_vlan_devices:
        await device.turn_off()
```

### Direct Device Control

```python
# Control device by IP address (uses intelligent transport selection)
await controller.control_device("192.168.1.100", turn_on=True)
await controller.control_device("192.168.1.100", brightness=75)
await controller.control_device("192.168.1.100", color_rgb=(0, 255, 0))
```

### Color Temperature Range

Most models accept white light between 2000 K and 9000 K. Models with a different
range declare their own, and commands are clamped to it:

```python
device.temperature_range          # GoveeTemperatureRange(min_kelvin=2000, max_kelvin=9000)
min_kelvin, max_kelvin = device.temperature_range

await device.set_temperature(9000)   # clamped to the model's maximum
```

Register a model with a custom range in `GOVEE_LIGHT_CAPABILITIES`:

```python
"H0000": create_with_capabilities(
    True, True, True, 0, True, temperature_range=(2700, 6500)
),
```

### Library Scenes

`set_scene()` plays one of the model's firmware scenes, listed in
`device.capabilities.available_scenes`. They come from Govee's per-model scene
library and are the ones that play from their scene code alone; see
[SUPPORTED_DEVICES.md](SUPPORTED_DEVICES.md) for each model's list.

```python
await device.set_scene("sunset")
```

The rest of the library's scenes (most of the ones the Govee app shows) need a
parameter blob and can be sent with their library code and that blob:

```python
# "Halloween B" on an H706C: sceneCode and base64-decoded scenceParam
# from the model's scene library entry
await device.set_scene_code(11158, scene_param)

await device.set_scene_code(8)   # a scene without parameters
```

Obtaining the library is outside the scope of this package. The encoding is the
one used by [govee2mqtt](https://github.com/wez/govee2mqtt).

### Music Modes

`set_music_mode()` starts a mode that reacts to sound through the light's
built-in microphone. The model's modes are listed in
`device.capabilities.music_effects`; only the H6076 is enabled so far, the one
model they have been tested on. The sensitivity goes from 0 to 99 (the default
is 99).

```python
await device.set_music_mode("music_torch", sensitivity=50)
```

Some modes use a color palette. It is deliberately fixed to the seven colors the
Govee app sent when the commands were captured, from red to violet.

The commands come from
[ha-govee-local-segments](https://github.com/scroom/ha-govee-local-segments) and
the meaning of their bytes from
[ha-govee-led-ble](https://github.com/teh-hippo/ha-govee-led-ble).

## Documentation

- **[Supported Devices](SUPPORTED_DEVICES.md)** - Auto-generated list of known device models and their capabilities
- **[Network Mask Configuration Guide](NETWORK_MASKS.md)** - Comprehensive guide for multi-network setups
- **[API Reference](https://github.com/Galorhallen/govee-local-api)** - Full API documentation

## Use Cases

- **Home Networks**: Simple single-interface setup
- **Small Office**: Multi-interface with heuristic matching
- **Enterprise/VLAN**: Network mask configuration for precise routing
- **IoT Deployments**: Isolated network segments with dedicated interfaces
- **Multi-Building**: Physically separated networks with same IP ranges
