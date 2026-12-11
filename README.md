# chimera-sbig

Chimera plugin for [Santa Barbara Instrument Group (SBIG)](https://en.wikipedia.org/wiki/Santa_Barbara_Instrument_Group) cameras and filter wheels.

This is a plugin for the [Chimera observatory control system](https://github.com/astroufsc/chimera).

## Installation

This plugin depends on the SBIG Universal Driver library `libsbigudrv.so`
installed on the system `LD_LIBRARY_PATH`. On Ubuntu, it can be installed
with:

```bash
sudo apt-get install libsbigudrv2-dev
```

Then, install the plugin:

```bash
pip install -U git+https://github.com/astroufsc/chimera-sbig.git
```

## Configuration Example

Add the following to your `chimera.config` file:

```yaml
camera:
  - name: st7
    type: SBIG
    filters: [R, G, B, RGB, CLEAR]
    # optional: per-filter focus offsets, in focuser units
    focuser: /Focuser/0
    focus_offsets: {G: 100, B: -50}
```

- `filters` is a YAML list in wheel slot order (slot 1 first); a string or a
  mapping is rejected. Leave it out for a camera without a filter wheel.
- At start-up the wheel moves to the first filter without applying its focus
  offset, so list a 0-offset filter first.
- `ccd: TRACKING` selects the tracking CCD (default `IMAGING`).

## Tested Hardware

This plugin was tested on:

* SBIG ST7 USB with an SBIG filter wheel (model not recorded; the driver
  speaks the CFW8 protocol, slots 1-5)

The Python 3 port has **not** been tested against real hardware yet.

## Development

### Setup Development Environment

```bash
# Clone the repository
git clone https://github.com/astroufsc/chimera-sbig.git
cd chimera-sbig

# Install dependencies
uv sync

# Install pre-commit hooks
uv run pre-commit install --install-hooks
```

### Running Tests

```bash
uv run pytest
```

### Code Quality

This project uses:
- [Ruff](https://docs.astral.sh/ruff/) for linting and formatting
- [pre-commit](https://pre-commit.com/) for automated checks

```bash
# Run linter
uv run ruff check

# Run formatter
uv run ruff format

# Run all pre-commit hooks
uv run pre-commit run --all-files
```

## License

GPL-2.0-or-later

## Contact

For more information, contact us on chimera's discussion list:
https://groups.google.com/forum/#!forum/chimera-discuss

Bug reports and patches are welcome and can be sent over our GitHub page:
https://github.com/astroufsc/chimera-sbig
