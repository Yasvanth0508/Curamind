"""Remove the background from a portrait photo (design asset tool).

Usage: tools\\imgvenv\\Scripts\\python.exe web\\tools\\cutout.py <input.jpg> <output.png>
Uses rembg's 'isnet-general-use' model (downloaded once to ~/.u2net), keeps a soft alpha edge
for hair, and trims to the subject's bounding box.
"""
import sys

from PIL import Image
from rembg import new_session, remove

source, target = sys.argv[1], sys.argv[2]
session = new_session('isnet-general-use')
with Image.open(source) as image:
    cut = remove(image.convert('RGB'), session=session, post_process_mask=True)
bbox = cut.getchannel('A').point(lambda a: 255 if a > 8 else 0).getbbox()
cut = cut.crop(bbox)
cut.save(target, optimize=True)
print(f'{target}: {cut.size[0]}x{cut.size[1]}')
