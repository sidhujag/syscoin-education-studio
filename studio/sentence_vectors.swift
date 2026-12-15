// Offline sentence vectors. Only the resident Apple models are used.
import Foundation
import NaturalLanguage

struct Request: Decodable {
    let id: Int
    let texts: [String]
}

struct Vector: Encodable {
    let model: String
    let data: Data
}

struct Response: Encodable {
    let id: Int
    let vectors: [Vector?]
}

final class Encoder {
    private lazy var english = NLEmbedding.sentenceEmbedding(for: .english)
    private lazy var spanish = NLEmbedding.sentenceEmbedding(for: .spanish)

    private func detect(_ text: String) -> NLLanguage {
        guard text.unicodeScalars.count >= 12, text.contains(where: \.isWhitespace) else {
            return .english
        }
        let recognizer = NLLanguageRecognizer()
        recognizer.processString(text)
        guard let language = recognizer.dominantLanguage,
              (recognizer.languageHypotheses(withMaximum: 2)[language] ?? 0) >= 0.65 else {
            return .english
        }
        return language
    }

    func vector(_ text: String) -> Vector? {
        guard !text.isEmpty, text.unicodeScalars.count <= 4096 else { return nil }
        let language = detect(text)
        let model: NLEmbedding?
        switch language {
        case .english: model = english
        case .spanish: model = spanish
        default: return nil
        }
        guard let model, (1...2048).contains(model.dimension),
              let values = model.vector(for: text), values.count == model.dimension else { return nil }
        let norm = values.reduce(0.0) { $0 + $1 * $1 }.squareRoot()
        guard norm.isFinite, norm > 0 else { return nil }
        let bits = values.map { Float($0 / norm).bitPattern.littleEndian }
        let key = "apple-nl-sentence:\(language.rawValue):r\(model.revision):d\(model.dimension)"
        return Vector(model: key, data: bits.withUnsafeBytes { Data($0) })
    }
}

let encoder = Encoder()
let decoder = JSONDecoder()
let writer = JSONEncoder()
writer.outputFormatting = [.withoutEscapingSlashes]
while let line = readLine() {
    autoreleasepool {
        guard line.utf8.count <= 128 * 1024,
              let request = try? decoder.decode(Request.self, from: Data(line.utf8)),
              request.texts.count <= 4 else { exit(1) }
        let vectors = request.texts.map { text in autoreleasepool { encoder.vector(text) } }
        guard var reply = try? writer.encode(Response(id: request.id, vectors: vectors)) else { exit(1) }
        reply.append(10)
        FileHandle.standardOutput.write(reply)
    }
}
