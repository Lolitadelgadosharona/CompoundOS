// Draws the app icon, a growing curve, as a 1024 px PNG at the path given.
import AppKit

let image = NSBitmapImageRep(
    bitmapDataPlanes: nil, pixelsWide: 1024, pixelsHigh: 1024, bitsPerSample: 8,
    samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
    bytesPerRow: 0, bitsPerPixel: 0)!
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: image)
NSColor(red: 0.122, green: 0.357, blue: 0.263, alpha: 1).setFill()
NSBezierPath(
    roundedRect: NSRect(x: 100, y: 100, width: 824, height: 824), xRadius: 185, yRadius: 185
).fill()
NSColor.white.set()
let curve = NSBezierPath()
curve.lineWidth = 62
curve.lineCapStyle = .round
curve.move(to: NSPoint(x: 262, y: 330))
curve.curve(
    to: NSPoint(x: 740, y: 706), controlPoint1: NSPoint(x: 520, y: 340),
    controlPoint2: NSPoint(x: 680, y: 480))
curve.stroke()
NSBezierPath(ovalIn: NSRect(x: 676, y: 642, width: 128, height: 128)).fill()
try! image.representation(using: .png, properties: [:])!
    .write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
