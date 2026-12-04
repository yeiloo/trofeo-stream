import AppKit
import SwiftUI

final class AppDelegate: NSObject, NSApplicationDelegate {
    /// `--demo [region]` shows sample device data without touching USB (UI review).
    @MainActor lazy var model: AppModel = {
        let arguments = CommandLine.arguments
        guard arguments.contains("--demo") else { return AppModel() }
        let model = AppModel(probe: false)
        model.loadDemo(mode: arguments.contains("region") ? .region : .virtualDisplay)
        // `--pick X,Y,W,H`: open the selection frame on that region once the window is up (UI review).
        if let index = arguments.firstIndex(of: "--pick"), index + 1 < arguments.count {
            let v = arguments[index + 1].split(separator: ",").compactMap { Double($0) }
            if v.count == 4 { model.region = CGRect(x: v[0], y: v[1], width: v[2], height: v[3]) }
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { model.pickRegion() }
            if arguments.contains("--pick-confirm") {  // confirm untouched and print the result
                DispatchQueue.main.asyncAfter(deadline: .now() + 3) {
                    RegionPicker.shared.confirm()
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) {  // after the window unfolds
                        print("REGION \(model.region.map { "\($0)" } ?? "nil")")
                        exit(0)
                    }
                }
            }
        }
        return model
    }()

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false  // Keep streaming from the menu bar.
    }

    @MainActor
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard model.isActive else { return .terminateNow }
        Task {
            await model.stop()
            sender.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }
}

struct TrofeoStreamApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate

    var body: some Scene {
        Window("Trofeo Stream", id: "main") {
            ContentView()
                .environmentObject(delegate.model)
                .frame(minWidth: 880, minHeight: 640)
        }
        .defaultSize(width: 1040, height: 760)
        .windowToolbarStyle(.unified(showsTitle: true))
        .commands {
            CommandGroup(replacing: .newItem) {}
        }

        MenuBarExtra {
            MenuContent().environmentObject(delegate.model)
        } label: {
            MenuBarIcon().environmentObject(delegate.model)
        }
    }
}

private struct MenuBarIcon: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        Image(systemName: model.phase == .streaming ? "rectangle.inset.filled" : "rectangle.on.rectangle")
    }
}

/// `TrofeoStream --snapshot out.png [region|virtual] [light|dark] [portrait]` renders the window offscreen with sample data.
@MainActor
private func snapshot(_ args: [String]) {
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let model = AppModel(probe: false)
    model.loadDemo(mode: args.contains("virtual") ? .virtualDisplay : .region)
    if args.contains("portrait") { model.settings.rotation = 90 }
    let size = NSSize(width: 1040, height: 760)
    let hosting = NSHostingView(rootView: ContentView().environmentObject(model)
        .background(Color(nsColor: .windowBackgroundColor)).frame(width: size.width, height: size.height))
    let window = NSWindow(contentRect: NSRect(origin: .zero, size: size), styleMask: [.titled], backing: .buffered,
                          defer: false)
    window.appearance = NSAppearance(named: args.contains("light") ? .aqua : .darkAqua)
    window.contentView = hosting
    // Order the window in far outside every display so layer-backed scroll views actually draw.
    window.setFrameOrigin(NSPoint(x: -20000, y: -20000))
    window.orderFrontRegardless()
    hosting.layoutSubtreeIfNeeded()
    RunLoop.main.run(until: Date().addingTimeInterval(1.0))
    let rep = hosting.bitmapImageRepForCachingDisplay(in: hosting.bounds)!
    hosting.cacheDisplay(in: hosting.bounds, to: rep)
    try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: args[0]))
    window.orderOut(nil)
}

if let index = CommandLine.arguments.firstIndex(of: "--snapshot"), index + 1 < CommandLine.arguments.count {
    MainActor.assumeIsolated { snapshot(Array(CommandLine.arguments[(index + 1)...])) }
    exit(0)
}

TrofeoStreamApp.main()
