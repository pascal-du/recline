"""Render the path-only SVG logos with Quartz and write ICNS (build tools only)."""
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import Foundation as F
import Quartz as Q
from PIL import Image

ROOT = Path(__file__).resolve().parent


def path_from_svg(data):
    tokens = iter(re.findall(r"[MLCHVZ]|-?\d+(?:\.\d+)?", data))
    path = Q.CGPathCreateMutable()
    x = y = 0
    for command in tokens:
        if command == "M":
            x, y = float(next(tokens)), float(next(tokens))
            Q.CGPathMoveToPoint(path, None, x, y)
        elif command == "L":
            x, y = float(next(tokens)), float(next(tokens))
            Q.CGPathAddLineToPoint(path, None, x, y)
        elif command == "H":
            x = float(next(tokens))
            Q.CGPathAddLineToPoint(path, None, x, y)
        elif command == "V":
            y = float(next(tokens))
            Q.CGPathAddLineToPoint(path, None, x, y)
        elif command == "C":
            values = [float(next(tokens)) for _ in range(6)]
            Q.CGPathAddCurveToPoint(path, None, *values)
            x, y = values[-2:]
        elif command == "Z":
            Q.CGPathCloseSubpath(path)
        else:
            raise ValueError(f"Unsupported path token: {command}")
    return path


def color(value):
    return tuple(int(value[index:index + 2], 16) / 255 for index in (1, 3, 5)) + (1,)


def render(source, destination, width, height):
    svg = ET.parse(source).getroot()
    left, top, vw, vh = map(float, svg.attrib["viewBox"].split())
    context = Q.CGBitmapContextCreate(None, width, height, 8, width * 4,
                                    Q.CGColorSpaceCreateDeviceRGB(), Q.kCGImageAlphaPremultipliedLast)
    scale = min(width / vw, height / vh)
    Q.CGContextTranslateCTM(context, (width - vw * scale) / 2, height - (height - vh * scale) / 2)
    Q.CGContextScaleCTM(context, scale, -scale)
    Q.CGContextTranslateCTM(context, -left, -top)
    for node in svg:
        if node.tag.rsplit("}", 1)[-1] != "path":
            continue
        path = path_from_svg(node.attrib["d"])
        fill = node.attrib.get("fill", "#000000")
        if fill != "none":
            Q.CGContextSetRGBFillColor(context, *color(fill))
            Q.CGContextAddPath(context, path)
            Q.CGContextFillPath(context)
        if "stroke" in node.attrib:
            Q.CGContextSetRGBStrokeColor(context, *color(node.attrib["stroke"]))
            Q.CGContextSetLineWidth(context, float(node.attrib.get("stroke-width", 1)))
            Q.CGContextSetLineCap(context, Q.kCGLineCapRound)
            Q.CGContextSetLineJoin(context, Q.kCGLineJoinRound)
            Q.CGContextAddPath(context, path)
            Q.CGContextStrokePath(context)
    image = Q.CGBitmapContextCreateImage(context)
    output = Q.CGImageDestinationCreateWithURL(F.NSURL.fileURLWithPath_(str(destination)), "public.png", 1, None)
    Q.CGImageDestinationAddImage(output, image, None)
    if not Q.CGImageDestinationFinalize(output):
        raise RuntimeError(f"Cannot save {destination}")


if __name__ == "__main__":
    render(ROOT / "Recline.svg", ROOT / "Recline.png", 1024, 1024)
    Image.open(ROOT / "Recline.png").save(ROOT / "Recline.icns", format="ICNS")
    render(ROOT / "StatusIcon.svg", ROOT / "StatusIcon.png", 18, 18)
    render(ROOT / "StatusIcon.svg", ROOT / "StatusIcon@2x.png", 36, 36)
    print("Rendered app icon and 1×/2× menu-bar templates")
