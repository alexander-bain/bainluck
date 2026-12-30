import Foundation
#if canImport(UIKit)
import UIKit
#endif
#if canImport(Vision)
import Vision
#endif

enum DailyGameAXTreeCall227 {
    #if canImport(UIKit)
    private nonisolated(unsafe) static var automationEnabled = false

    static func ensureAutomationEnabled() {
        guard !automationEnabled else { return }
        automationEnabled = true
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(1)
    }

    static func children(of element: NSObject) -> [NSObject] {
        var children: [NSObject] = []
        let count = element.accessibilityElementCount()
        if count != NSNotFound && count > 0 {
            for index in 0..<count {
                if let child = element.accessibilityElement(at: index) as? NSObject {
                    children.append(child)
                }
            }
        }
        if let elements = element.accessibilityElements as? [NSObject] {
            children.append(contentsOf: elements)
        }
        if let view = element as? UIView {
            children.append(contentsOf: view.subviews)
        } else if let vc = element as? UIViewController {
            children.append(vc.view)
            children.append(contentsOf: vc.children)
        }
        return children
    }

    @MainActor
    static func strings(in root: NSObject) -> [String] {
        ensureAutomationEnabled()
        var queue: [NSObject] = [root]
        var visited: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        var out: [String] = []
        while !queue.isEmpty {
            let current = queue.removeFirst()
            if let label = current.accessibilityLabel?.trimmingCharacters(in: .whitespacesAndNewlines),
               !label.isEmpty {
                out.append(label)
            }
            if let value = current.accessibilityValue?.trimmingCharacters(in: .whitespacesAndNewlines),
               !value.isEmpty {
                out.append(value)
            }
            if let labelView = current as? UILabel,
               let text = labelView.text?.trimmingCharacters(in: .whitespacesAndNewlines),
               !text.isEmpty {
                out.append(text)
            }
            if let button = current as? UIButton,
               let title = button.currentTitle?.trimmingCharacters(in: .whitespacesAndNewlines),
               !title.isEmpty {
                out.append(title)
            }
            if let tf = current as? UITextField {
                if let t = tf.text?.trimmingCharacters(in: .whitespacesAndNewlines), !t.isEmpty {
                    out.append(t)
                }
                if let p = tf.placeholder?.trimmingCharacters(in: .whitespacesAndNewlines), !p.isEmpty {
                    out.append(p)
                }
            }
            for child in children(of: current) {
                if visited.insert(ObjectIdentifier(child)).inserted {
                    queue.append(child)
                }
            }
        }
        return out
    }

    @MainActor
    static func text(in root: NSObject, separator: String = " ") -> String {
        strings(in: root).joined(separator: separator)
    }

    /// SwiftUI's own elements answer to `accessibilityIdentifier` without declaring the protocol for it,
    /// so the cast alone finds no SwiftUI button (#16314).
    private static func axIdentifier(of element: NSObject) -> String? {
        if let declared = (element as? UIAccessibilityIdentification)?.accessibilityIdentifier {
            return declared
        }
        guard element.responds(to: NSSelectorFromString("accessibilityIdentifier")) else { return nil }
        return element.value(forKey: "accessibilityIdentifier") as? String
    }

    static func element(identifiedBy identifier: String, in root: NSObject) -> NSObject? {
        var queue: [NSObject] = [root]
        var visited: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        while !queue.isEmpty {
            let current = queue.removeFirst()
            if axIdentifier(of: current) == identifier {
                return current
            }
            for child in children(of: current) {
                if visited.insert(ObjectIdentifier(child)).inserted {
                    queue.append(child)
                }
            }
        }
        return nil
    }

    static func element(in root: NSObject, matchingLabel predicate: (String) -> Bool) -> NSObject? {
        var queue: [NSObject] = [root]
        var visited: Set<ObjectIdentifier> = [ObjectIdentifier(root)]
        while !queue.isEmpty {
            let current = queue.removeFirst()
            if let label = current.accessibilityLabel, predicate(label) {
                return current
            }
            for child in children(of: current) {
                if visited.insert(ObjectIdentifier(child)).inserted {
                    queue.append(child)
                }
            }
        }
        return nil
    }

    static func firstScrollView(in view: UIView) -> UIScrollView? {
        if let sv = view as? UIScrollView, sv.contentSize.height > 100 {
            return sv
        }
        for sub in view.subviews {
            if let found = firstScrollView(in: sub) {
                return found
            }
        }
        return nil
    }

    /// Collects accessibility strings across the entire scroll height (slice by slice)
    /// when a `UIScrollView` is present so lazy offscreen containers materialize.
    @MainActor
    static func collectScrollAwareStrings(in host: UIViewController) -> [String] {
        ensureAutomationEnabled()
        var collected = strings(in: host)
        var seen = Set(collected)
        if let sv = firstScrollView(in: host.view), sv.contentSize.height > sv.bounds.height + 10 {
            let originalOffset = sv.contentOffset
            let topInset = sv.adjustedContentInset.top
            let startY = -topInset
            let maxOffset = max(startY, sv.contentSize.height + sv.adjustedContentInset.bottom - sv.bounds.height)
            let step = max(250, sv.bounds.height - max(120, topInset + 60))
            var y = startY
            while true {
                let clampedY = min(y, maxOffset)
                sv.setContentOffset(CGPoint(x: 0, y: clampedY), animated: false)
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                RunLoop.current.run(until: Date().addingTimeInterval(0.02))
                for s in strings(in: host) where seen.insert(s).inserted {
                    collected.append(s)
                }
                if clampedY >= maxOffset - 0.5 { break }
                y += step
            }
            sv.setContentOffset(originalOffset, animated: false)
            host.view.layoutIfNeeded()
        }
        return collected
    }
    #if canImport(Vision)
    /// Detects drawn truncation ellipses directly from the rendered image.
    static func drawnEllipsisLines(
        in image: UIImage,
        ignoring: [String] = [],
        ignoringLinePrefixes: [String] = []
    ) throws -> [String] {
        guard let cg = image.cgImage else {
            throw NSError(
                domain: "DailyGameAXTreeCall227",
                code: 1,
                userInfo: [NSLocalizedDescriptionKey: "Missing cgImage for drawn ellipsis check"]
            )
        }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        let handler = VNImageRequestHandler(cgImage: cg, options: [:])
        try handler.perform([req])
        let lines = (req.results ?? [])
            .compactMap { $0.topCandidates(1).first?.string }
            .filter { line in
                !ignoringLinePrefixes.contains { prefix in line.hasPrefix(prefix) }
            }
        var joined = lines.joined(separator: " ")
        for skip in ignoring {
            joined = joined
                .replacingOccurrences(of: skip, with: "")
                .replacingOccurrences(of: skip.replacingOccurrences(of: "'", with: "’"), with: "")
        }
        guard joined.contains("…") || joined.contains("...") else {
            return []
        }
        let matching = lines.filter { $0.contains("…") || $0.contains("...") }
        return matching.isEmpty ? [joined] : matching
    }
    #endif
    #endif
}
