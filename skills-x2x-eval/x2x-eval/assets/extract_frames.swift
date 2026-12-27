// x2x-eval 视频帧抽取（macOS AVFoundation 回退通道；ffmpeg 缺失时使用）。
// 用法：swift extract_frames.swift <video.mp4> <out_dir> <fps>
// 输出 f0001.png...（与 ffmpeg 抽帧命名一致，供 video_metrics.py 消费）。
// 只读输入视频；输出帧为 PNG，分辨率保持原视频。
import AVFoundation
import AppKit

func fail(_ msg: String) -> Never {
    FileHandle.standardError.write(("ERROR: " + msg + "\n").data(using: .utf8)!)
    exit(1)
}

let args = CommandLine.arguments
if args.count < 4 { fail("usage: extract_frames.swift <video> <out_dir> <fps>") }
let videoURL = URL(fileURLWithPath: args[1])
let outDir = args[2]
let fps = Double(args[3]) ?? 4.0

let asset = AVURLAsset(url: videoURL)
guard let track = asset.tracks(withMediaType: .video).first else { fail("no video track") }
let duration = CMTimeGetSeconds(asset.duration)
guard duration > 0, duration.isFinite else { fail("bad duration") }

try? FileManager.default.createDirectory(atPath: outDir, withIntermediateDirectories: true)
let gen = AVAssetImageGenerator(asset: asset)
gen.appliesPreferredTrackTransform = true
gen.requestedTimeToleranceBefore = .zero
gen.requestedTimeToleranceAfter = CMTime(value: 1, timescale: Int32(fps))
gen.maximumSize = CGSize(width: 1080, height: 2400)

var index = 0
var lastError: String? = nil
var t = 0.0
while t < duration {
    let cm = CMTimeMakeWithSeconds(t, preferredTimescale: 600)
    do {
        let cg = try gen.copyCGImage(at: cm, actualTime: nil)
        let rep = NSBitmapImageRep(cgImage: cg)
        guard let png = rep.representation(using: .png, properties: [:]) else {
            fail("png encode failed at t=\(t)")
        }
        index += 1
        let name = String(format: "%@/f%04d.png", outDir, index)
        try png.write(to: URL(fileURLWithPath: name))
    } catch {
        // 单帧抽取失败跳过（容忍尾部不完整帧），但记录错误以识别全片解码失败（如沙箱 VideoToolbox -12911）
        lastError = "\(error)"
    }
    t += 1.0 / fps
}
if index == 0, let err = lastError {
    fail("DECODE_ERROR: 0 frames decoded (\(err))")
}
print("FRAMES \(index) DURATION \(duration)")
