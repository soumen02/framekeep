import Foundation
import Vision

// One JSON path per line. With --verify, also measure native distance to the first print.
let verify = CommandLine.arguments.contains("--verify")
var reference: VNFeaturePrintObservation?
while let line = readLine() {
    autoreleasepool {
        do {
            let path = try JSONDecoder().decode(String.self, from: Data(line.utf8))
            let request = VNGenerateImageFeaturePrintRequest()
            request.revision = 2
            request.imageCropAndScaleOption = .scaleFit
            try VNImageRequestHandler(url: URL(fileURLWithPath: path)).perform([request])
            guard let printout = request.results?.first as? VNFeaturePrintObservation,
                  printout.elementType == .float, printout.elementCount == 768 else {
                print("null")
                return
            }
            var result: [String: Any] = ["revision": printout.requestRevision,
                                         "data": printout.data.base64EncodedString()]
            if verify {
                let first = reference ?? printout
                reference = first
                var distance: Float = 0
                try printout.computeDistance(&distance, to: first)
                result["distance"] = distance
            }
            let data = try JSONSerialization.data(withJSONObject: result)
            print(String(decoding: data, as: UTF8.self))
        } catch {
            print("null")
        }
    }
}
