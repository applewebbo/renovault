"""Generate a 1024x1024 PNG app icon for Renovault using macOS AppKit."""

from __future__ import annotations

import sys
from pathlib import Path

import AppKit
import Foundation


def render_icon(output_png: Path, size: int = 1024) -> None:
    """Render the Renovault architectural house icon to a PNG file."""
    rep = AppKit.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None,
        size,
        size,
        8,
        4,
        True,
        False,
        AppKit.NSCalibratedRGBColorSpace,
        0,
        0,
    )
    ctx = AppKit.NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
    AppKit.NSGraphicsContext.saveGraphicsState()
    AppKit.NSGraphicsContext.setCurrentContext_(ctx)

    # Rounded square warm stone background
    margin = size * 0.08
    card_rect = Foundation.NSMakeRect(margin, margin, size - 2 * margin, size - 2 * margin)
    bg_path = AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
        card_rect, size * 0.20, size * 0.20
    )
    AppKit.NSColor.colorWithCalibratedRed_green_blue_alpha_(0.96, 0.94, 0.90, 1.0).setFill()
    bg_path.fill()

    # Subtle architectural border
    AppKit.NSColor.colorWithCalibratedRed_green_blue_alpha_(0.78, 0.74, 0.67, 1.0).setStroke()
    bg_path.setLineWidth_(size * 0.015)
    bg_path.stroke()

    # House silhouette matching the Renovault SVG logo (terracotta primary accent)
    primary = AppKit.NSColor.colorWithCalibratedRed_green_blue_alpha_(0.72, 0.31, 0.19, 1.0)
    primary.setStroke()

    def pt(x: float, y: float) -> Foundation.NSPoint:
        # Map 36x36 SVG coordinate space (top-down) to AppKit bottom-up coordinates
        scale = size / 36.0
        return Foundation.NSMakePoint(x * scale, (36.0 - y) * scale)

    house = AppKit.NSBezierPath.bezierPath()
    house.setLineWidth_(size * 0.042)
    house.setLineJoinStyle_(AppKit.NSMiterLineJoinStyle)
    house.setLineCapStyle_(AppKit.NSSquareLineCapStyle)
    house.moveToPoint_(pt(8, 28))
    house.lineToPoint_(pt(8, 15.5))
    house.lineToPoint_(pt(18, 8))
    house.lineToPoint_(pt(28, 15.5))
    house.lineToPoint_(pt(28, 28))
    house.stroke()

    door = AppKit.NSBezierPath.bezierPath()
    door.setLineWidth_(size * 0.042)
    door.moveToPoint_(pt(13.5, 28))
    door.lineToPoint_(pt(13.5, 20))
    door.lineToPoint_(pt(22.5, 20))
    door.lineToPoint_(pt(22.5, 28))
    door.stroke()

    AppKit.NSGraphicsContext.restoreGraphicsState()

    png_data = rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {})
    output_png.parent.mkdir(parents=True, exist_ok=True)
    png_data.writeToFile_atomically_(str(output_png), True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: generate_icon.py <output.png>")
    render_icon(Path(sys.argv[1]))
