// Write one greyscale PNG beside each decoded sample. No network or photos access.
import Foundation
import Vision
import CoreImage
import ImageIO
import CoreVideo

enum MaskError: Error { case noSubject, usage }

@available(macOS 14.0, *)
func extract() throws {
    guard CommandLine.arguments.count == 3 else { throw MaskError.usage }
    let folder = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true)
    let files = try FileManager.default.contentsOfDirectory(at: folder,
        includingPropertiesForKeys: nil).filter { $0.pathExtension == "jpg" }
        .sorted { $0.lastPathComponent < $1.lastPathComponent }
    let context = CIContext(options: [.cacheIntermediates: false, .workingColorSpace: NSNull()])
    let people = VNGeneratePersonSegmentationRequest()
    people.qualityLevel = .accurate
    people.outputPixelFormat = kCVPixelFormatType_OneComponent8
    var succeeded = 0
    for file in files {
        do {
            try autoreleasepool {
                let handler = VNImageRequestHandler(url: file, options: [:])
                let buffer: CVPixelBuffer
                if CommandLine.arguments[1] == "person" {
                    try handler.perform([people])
                    guard let result = people.results?.first else { throw MaskError.noSubject }
                    buffer = result.pixelBuffer
                } else {
                    let req = VNGenerateForegroundInstanceMaskRequest()
                    try handler.perform([req])
                    guard let obs = req.results?.first, !obs.allInstances.isEmpty else {
                        throw MaskError.noSubject
                    }
                    buffer = try obs.generateScaledMaskForImage(forInstances: obs.allInstances, from: handler)
                }
                let image = CIImage(cvPixelBuffer: buffer, options: [.colorSpace: NSNull()])
                let out = file.deletingPathExtension().appendingPathExtension("png")
                try context.writePNGRepresentation(of: image, to: out, format: .L8,
                    colorSpace: CGColorSpaceCreateDeviceGray())
                succeeded += 1
            }
        } catch {
            if succeeded == 0 { fputs("No foreground for \(file.lastPathComponent). \(error)\n", stderr) }
        }
    }
    if succeeded == 0 { throw MaskError.noSubject }
}

do {
    if #available(macOS 14.0, *) { try extract() } else { throw MaskError.usage }
} catch {
    fputs("Subject extraction could not finish. Try motion mode.\n", stderr)
    exit(1)
}
