// Optional macOS Vision adapter. Usage: swift page_ocr.swift <source|target> <png> ...
import CryptoKit
import Foundation
import Vision

let args = CommandLine.arguments
guard args.count >= 3, ["source", "target"].contains(args[1]) else {
    fatalError("usage: swift page_ocr.swift <source|target> <png> ...")
}
for file in args.dropFirst(2) {
    let url = URL(fileURLWithPath: file)
    let bytes = try Data(contentsOf: url)
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    if #available(macOS 13.0, *) { request.automaticallyDetectsLanguage = true }
    do {
        try VNImageRequestHandler(data: bytes, options: [:]).perform([request])
    } catch {
        fputs("VISION_OCR_ERROR: \(file): \(error)\n", stderr)
        exit(2)
    }
    let lines: [[String: Any]] = (request.results ?? []).compactMap { observation in
        guard let text = observation.topCandidates(1).first?.string else { return nil }
        let b = observation.boundingBox
        return ["text": text, "bounds": [b.minX, 1 - b.maxY, b.width, b.height]]
    }
    let record: [String: Any] = [
        "state": url.deletingPathExtension().lastPathComponent, "end": args[1],
        "sha256": SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined(),
        "lines": lines
    ]
    let out = url.deletingPathExtension().appendingPathExtension("ocr.json")
    try JSONSerialization.data(withJSONObject: record, options: [.sortedKeys]).write(to: out, options: .atomic)
}
