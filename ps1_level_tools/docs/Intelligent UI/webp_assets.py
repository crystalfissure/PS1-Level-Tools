"""Create tutorial WebP delivery images using the repository's guide-image policy.

Run with a Python installation that has Pillow. With no arguments, convert any
practice-render PNGs and the footprint thumbnail used by this workshop.
Pass individual PNG paths to convert only newly rendered images.

The project keeps practice renders as WebP only: once a render's WebP is written and
checked, its PNG is deleted (pass --keep-png to keep it). The footprint thumbnail is the
exception: Blender's native gallery needs its PNG, so that one is never deleted.
"""
import argparse
from pathlib import Path
import sys
import tempfile

WORKSHOP = Path(__file__).resolve().parent
REPOSITORY = WORKSHOP.parents[2]
sys.path.insert(0, str(REPOSITORY / 'tools'))
import convert_guide_images as converter
FOOTPRINT = REPOSITORY / 'ps1_level_tools' / 'footprints' / 'glimmer_star_island.png'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('images', type=Path, nargs='*', help='PNG master paths; default: workshop renders and footprint thumbnail')
    parser.add_argument('--force', action='store_true', help='re-encode even if an existing WebP is newer')
    parser.add_argument('--keep-png', action='store_true', help='keep each render PNG after its WebP is checked')
    args = parser.parse_args()
    sources = args.images or sorted(WORKSHOP.glob('practice/*/renders/*.png')) + [
        FOOTPRINT
    ]
    before = after = 0
    for source in sources:
        if source.suffix.lower() != '.png' or not source.is_file():
            parser.error(f'Expected an existing PNG master: {source.name}')
        if source.resolve() == FOOTPRINT.resolve():
            # Blender's native gallery still requires its PNG. A WebP beside it
            # would make the release packager omit that required PNG.
            target = WORKSHOP / 'assets' / 'glimmer_star_island.webp'
            result = None
            if args.force or not target.is_file() or target.stat().st_mtime < source.stat().st_mtime:
                target.parent.mkdir(exist_ok=True)
                with tempfile.TemporaryDirectory(prefix='ps1_webp_', dir=target.parent) as folder:
                    if not Path(folder).resolve().is_relative_to(target.parent.resolve()):
                        raise ValueError('Temporary conversion folder escaped the workshop assets directory')
                    master = Path(folder) / source.name
                    master.write_bytes(source.read_bytes())
                    result = converter.convert(master, force=True)
                    target.write_bytes(master.with_suffix('.webp').read_bytes())
        else:
            result = converter.convert(source, force=args.force)
            target = source.with_suffix('.webp')
        # Also validate unchanged, already-generated delivery files.
        with converter.Image.open(target) as decoded:
            decoded.load()
            if decoded.size != converter.load(source).size:
                raise ValueError(f'{target.name}: dimensions differ from the master')
        if converter.metadata_chunks(target.read_bytes()):
            raise ValueError(f'{target.name}: unexpected metadata')
        before += source.stat().st_size
        after += target.stat().st_size
        print(f'{target.name}: {result[0] if result else "up to date"}; {source.stat().st_size} -> {target.stat().st_size} bytes')
        if not args.keep_png and source.resolve() != FOOTPRINT.resolve():
            source.unlink()    # the WebP above was read back and matched; it is the picture the project keeps
    print(f'Total: {before} -> {after} bytes; {100 * (1 - after / before):.1f}% smaller')
    return 0


if __name__ == '__main__':
    sys.exit(main())
