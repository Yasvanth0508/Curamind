"""Build responsive hero images from the clinician cut-out (U03).

Usage: tools\\imgvenv\\Scripts\\python.exe web\\tools\\build-hero-images.py [cutout.png]
Writes transparent WebP files at 480/720/960 px width next to the source PNG.
"""
import sys
from pathlib import Path

from PIL import Image

ASSETS = Path(__file__).resolve().parents[1] / 'src' / 'assets' / 'landing'
SOURCE = Path(sys.argv[1]) if len(sys.argv) > 1 else ASSETS / 'clinician-cutout.png'
WIDTHS = (480, 720, 960)

with Image.open(SOURCE) as original:
    image = original.convert('RGBA')
    for width in WIDTHS:
        height = round(image.height * width / image.width)
        resized = image.resize((width, height), Image.LANCZOS)
        target = ASSETS / f'clinician-{width}.webp'
        resized.save(target, 'WEBP', quality=82, method=6)
        print(f'{target.name}: {width}x{height}, {target.stat().st_size // 1024} KB')
