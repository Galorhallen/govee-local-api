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

To also read segment colours over Bluetooth LE (see
[Segment State over BLE](#segment-state-over-ble)), install the `ble` extra:

    pip install 'govee-local-api[ble]'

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

### Segment State over BLE

The LAN API can set segment colours but can't read them back. With the `ble`
extra installed, the controller can read them over Bluetooth LE into
`device.segments`. It is off by default; without the extra, enabling it logs a
warning and the controller works as usual.

```python
controller = GoveeController(
    ble_segments_enabled=True,
    ble_segments_interval=60,  # seconds between periodic reads per device
)

for index, segment in enumerate(device.segments or [], start=1):
    print(index, segment.brightness, segment.color)
```

- **Which lights:** only lights this controller is currently polling for LAN
  status and that answer: a `devStatus` request sent and a reply received,
  both within `evict_interval`. Replies to another LAN client's polls (Govee
  lights answer on a shared multicast group) don't count. The light must also
  report being on: switched-off lights are not queried, and every segment in
  `device.segments` reports off (keeping its last colour and brightness) until
  the light reports on again. A light that stops answering is not queried over Bluetooth until it
  answers again, and reads need `update_enabled` (the default).
- **When reads happen:** every LAN status reply drives the probe. A light
  that reports on is read when `ble_segments_interval` has passed since its
  last read (right away after discovery), and on the next status reply after
  a segment or scene command. Each read connects for about a second and then
  disconnects, so the Govee app is not locked out. A failed read keeps the
  last value and is retried after the same interval.
- **What you get:** one `GoveeSegment` per segment in the model's registry
  entry (segment 1 first), with `brightness`, `color` and `is_on`. The update
  callback fires when they change. `device.segments` is `None` until the first
  read, and while the light runs a scene, music or DIY effect.
  `device.segments_updated` tells when they were last confirmed.
- **Bluetooth address:** derived from the device fingerprint (its last 6 bytes),
  available as `device.ble_address`.
- **Home Assistant:** pass a resolver backed by HA's Bluetooth stack, which
  also reaches lights through ESPHome Bluetooth proxies:

  ```python
  GoveeController(
      ble_segments_enabled=True,
      ble_device_resolver=lambda address: _resolve(hass, address),
  )

  async def _resolve(hass, address):
      return bluetooth.async_ble_device_from_address(hass, address, connectable=True)
  ```

#### Polling flow

The LAN status poll runs for every registered light whatever its state; only
the BLE read behind it is gated.

```mermaid
flowchart TD
    timer["Update timer<br/>every update_interval (5 s)"] --> poll["LAN: send devStatus to every registered light<br/>(records the request)"]
    poll --> reply{"devStatus reply?"}
    reply -- no --> stale["No current status:<br/>not read once evict_interval passes"]
    reply -- yes --> update["device.update()<br/>segments report off while the light is off"]
    command["Segment or scene command"] --> due_now["Mark the light due"]
    due_now -.-> check
    update --> check{"Read now?<br/>has segments<br/>polled by this controller and answering<br/>reports ON<br/>no read running<br/>due: ble_segments_interval since last read"}
    check -- no --> skip["No BLE read<br/>segments keep their last values"]
    check -- yes --> read["BLE (one light at a time):<br/>connect, query mode aa 05 01"]
    read -- "fails / not found" --> failed["Keep last segments<br/>retry when due again"]
    read --> mode{"Segment mode (0x15)?"}
    mode -- no --> unknown["device.segments = None<br/>(scene, music, DIY)"]
    mode -- yes --> pages["Read ceil(segments / 3) pages aa a5<br/>disconnect"]
    pages --> store["device.segments updated<br/>update callback if changed"]
```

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
