import SwiftUI
import TrofeoCore

struct ContentView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        NavigationSplitView {
            Sidebar()
                .navigationSplitViewColumnWidth(min: 240, ideal: 260, max: 320)
        } detail: {
            Detail()
        }
    }
}

// MARK: - Sidebar

private struct Sidebar: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        Form {
            Section("副屏") {
                HStack(spacing: 8) {
                    StatusDot(color: dotColor, pulsing: model.phase != .idle)
                    Text(stateText)
                        .fontWeight(.semibold)
                        .lineLimit(1)
                        .contentTransition(.interpolate)
                    Spacer()
                    if model.probing {
                        ProgressView().controlSize(.small)
                    } else {
                        Button {
                            model.refresh()
                        } label: {
                            Image(systemName: "arrow.clockwise")
                        }
                        .buttonStyle(.borderless)
                        .disabled(model.isActive)
                        .help("重新检测副屏")
                    }
                }
                if let info = model.info {
                    LabeledContent("固件", value: info.firmware)
                        .help("能力位 0x" + String(info.capabilities, radix: 16, uppercase: true))
                    LabeledContent("连接") {
                        Text(connectionText(info))
                            .foregroundStyle(info.supportsJPEG && info.highSpeed != false ? .secondary : Color.orange)
                    }
                    .help(info.supportsJPEG ? "副屏用硬件解码 JPEG 整帧" : "这版固件只能收 RGB565 整帧，帧率较低")
                    if info.needsConfirmation {
                        LabeledContent("启动") {
                            Text("未确认").foregroundStyle(.orange)
                        }
                        .help("新刷入的固件需要用 trofeo open-confirm 确认，否则重启后回退")
                    }
                } else if !model.probing {
                    Text("用 USB 连接运行开放固件的 Trofeo Vision，然后点 \(Image(systemName: "arrow.clockwise")) 重新检测。")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
            }

            if model.info != nil {
                DeviceSettingsSection()
            }

            if !model.hasPermission {
                Section("录屏权限") {
                    Label("尚未授权录屏", systemImage: "exclamationmark.triangle.fill")
                        .foregroundStyle(.orange)
                    Button("请求权限…") { model.requestPermission() }
                }
            }
        }
        .formStyle(.grouped)
        .animation(.smooth(duration: 0.3), value: model.phase)
        .animation(.smooth(duration: 0.3), value: model.info?.firmware)
        .animation(.smooth(duration: 0.3), value: model.hasPermission)
    }

    private func connectionText(_ info: DisplayInfo) -> String {
        let speed = switch info.highSpeed { case true: "高速 USB"; case false: "全速 USB"; default: "USB" }
        return "\(speed) · \(info.supportsJPEG ? "硬件 JPEG" : "RGB565")"
    }

    private var dotColor: Color {
        switch model.phase {
        case .streaming: return model.connected ? .teal : .orange
        case .starting, .stopping: return .yellow
        case .idle: return model.info == nil ? .red : .green
        }
    }

    private var stateText: String {
        switch model.phase {
        case .streaming: return model.connected ? "推流中" : "已断开，等待重连…"
        case .starting: return "正在连接…"
        case .stopping: return "正在停止…"
        case .idle: return model.probing ? "正在检测…" : (model.info == nil ? "未连接" : "已连接")
        }
    }
}

// MARK: - Detail

private struct Detail: View {
    @EnvironmentObject private var model: AppModel
    /// A grouped Form caps its cards at about 700 pt and keeps at least 20 pt on each side. Capping the whole
    /// page at 740 pt holds the Form at that 20 pt inset, so the tiles, preview and buttons line up with it.
    static let margin: CGFloat = 20
    static let maxWidth: CGFloat = 740

    private var portrait: Bool { model.logicalSize.height > model.logicalSize.width }

    var body: some View {
        VStack(spacing: 0) {
            VStack(spacing: 14) {
                ModeTiles()
                if let banner = model.banner {
                    BannerView(banner: banner) { model.banner = nil }
                        .transition(.move(edge: .top).combined(with: .opacity))
                }
            }
            .padding(.horizontal, Self.margin)
            .padding(.top, 16)
            // One layout object for both orientations keeps view identity, so SwiftUI morphs the
            // preview from a wide strip into a tall column instead of cross-fading two copies.
            let layout = portrait ? AnyLayout(HStackLayout(alignment: .top, spacing: 0))
                                  : AnyLayout(VStackLayout(spacing: 0))
            layout {
                PanelPreview()
                    .frame(width: portrait ? 230 : nil, height: portrait ? nil : 200)
                    .frame(maxHeight: portrait ? .infinity : nil)
                    .padding(.leading, Self.margin)
                    .padding(.trailing, portrait ? 0 : Self.margin)
                    .padding(.top, 14)
                    .padding(.bottom, portrait ? 16 : 0)
                VStack(spacing: 0) {
                    ActionBar(compact: portrait)
                        .padding(.horizontal, Self.margin)
                        .padding(.top, 14)
                        .padding(.bottom, 4)
                    Form {
                        PictureSection()
                        switch model.mode {
                        case .virtualDisplay: VirtualSection()
                        case .region: RegionSection()
                        }
                    }
                    .formStyle(.grouped)
                    .scrollContentBackground(.hidden)
                }
            }
        }
        .frame(maxWidth: Self.maxWidth)
        .frame(maxWidth: .infinity)
        .animation(.spring(response: 0.5, dampingFraction: 0.86), value: portrait)
        .animation(.smooth(duration: 0.3), value: model.mode)
        .animation(.smooth(duration: 0.3), value: model.phase)
        .animation(.easeOut(duration: 0.2), value: model.banner)
    }
}

/// A small status light; it breathes while the stream is running.
private struct StatusDot: View {
    let color: Color
    let pulsing: Bool
    @State private var phase = false

    var body: some View {
        ZStack {
            Circle()
                .fill(color.opacity(0.35))
                .frame(width: 8, height: 8)
                .scaleEffect(pulsing && phase ? 2.4 : 1)
                .opacity(pulsing && phase ? 0 : 1)
            Circle()
                .fill(color)
                .frame(width: 8, height: 8)
                .shadow(color: color.opacity(0.7), radius: 3)
        }
        .frame(width: 12, height: 12)
        .animation(.smooth(duration: 0.3), value: color)
        .onAppear { restart() }
        .onChange(of: pulsing) { restart() }
    }

    private func restart() {
        phase = false
        guard pulsing else { return }
        withAnimation(.easeOut(duration: 1.4).repeatForever(autoreverses: false)) { phase = true }
    }
}

/// Two large, self-explaining mode choices instead of a small segmented control.
private struct ModeTiles: View {
    @EnvironmentObject private var model: AppModel
    @Namespace private var selection

    var body: some View {
        HStack(spacing: 12) {
            ModeTile(mode: .virtualDisplay, icon: "rectangle.badge.plus",
                     detail: "副屏作为扩展显示器，窗口拖过去即可", selection: selection)
            ModeTile(mode: .region, icon: "crop", detail: "框选屏幕上的任意区域推到副屏", selection: selection)
        }
        .disabled(model.isActive)
    }
}

private struct ModeTile: View {
    @EnvironmentObject private var model: AppModel
    let mode: AppModel.Mode
    let icon: String
    let detail: String
    let selection: Namespace.ID
    @State private var hovering = false

    var body: some View {
        let selected = model.mode == mode
        Button {
            withAnimation(.spring(response: 0.4, dampingFraction: 0.82)) { model.mode = mode }
            // First visit to region mode: go straight to placing the frame once the layout has settled.
            if mode == .region && model.region == nil && !model.isActive {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) { model.pickRegion() }
            }
        } label: {
            HStack(spacing: 12) {
                ZStack {
                    RoundedRectangle(cornerRadius: 10).fill(Color.accentColor.opacity(0.12))
                    if selected {
                        RoundedRectangle(cornerRadius: 10)
                            .fill(Color.accentColor.gradient)
                            .matchedGeometryEffect(id: "icon", in: selection)
                    }
                    Image(systemName: icon)
                        .font(.system(size: 22, weight: .medium))
                        .foregroundStyle(selected ? Color.white : Color.accentColor)
                        .symbolEffect(.bounce, value: selected)
                }
                .frame(width: 44, height: 44)
                VStack(alignment: .leading, spacing: 3) {
                    Text(mode.title).font(.headline)
                    Text(detail).font(.callout).foregroundStyle(.secondary).lineLimit(2)
                }
                Spacer(minLength: 0)
                Image(systemName: "checkmark.circle.fill")
                    .font(.title3)
                    .foregroundStyle(Color.accentColor)
                    .scaleEffect(selected ? 1 : 0.4)
                    .opacity(selected ? 1 : 0)
            }
            .padding(12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(RoundedRectangle(cornerRadius: 12))
            .background {
                RoundedRectangle(cornerRadius: 12).fill(.background.secondary)
                if selected {
                    RoundedRectangle(cornerRadius: 12)
                        .fill(Color.accentColor.opacity(0.08))
                        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Color.accentColor, lineWidth: 2))
                        .matchedGeometryEffect(id: "tile", in: selection)
                }
            }
            .overlay(RoundedRectangle(cornerRadius: 12)
                .strokeBorder(Color.secondary.opacity(hovering && !selected ? 0.45 : 0.2), lineWidth: 1))
            .scaleEffect(hovering && !selected && !model.isActive ? 1.012 : 1)
            .shadow(color: .black.opacity(hovering && !model.isActive ? 0.12 : 0), radius: 8, y: 3)
        }
        .buttonStyle(.plain)
        .opacity(model.isActive && !selected ? 0.5 : 1)
        .onHover { over in withAnimation(.smooth(duration: 0.18)) { hovering = over } }
    }
}

/// The high-frequency actions, large and directly under the preview.
private struct ActionBar: View {
    @EnvironmentObject private var model: AppModel
    /// Narrow column beside a portrait preview: secondary buttons show icons only.
    var compact = false
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 12) {
                if model.mode == .virtualDisplay {
                    statusText
                }
                buttons
            }
            if model.mode == .region {
                statusText.transition(.opacity)
            }
        }
        .controlSize(.extraLarge)
    }

    private var statusText: some View {
        Text(model.status)
            .foregroundStyle(.secondary)
            .font(.callout)
            .lineLimit(2)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentTransition(.opacity)
            .animation(.smooth(duration: 0.25), value: model.status)
    }

    @ViewBuilder private var buttons: some View {
            if model.mode == .region {
                Button(action: model.pickRegion) {
                    Label(model.region == nil ? "框选区域" : "重新框选", systemImage: "crop")
                        .frame(minWidth: compact ? nil : 120)
                }
                .labelStyle(compact ? AnyLabelStyle(.iconOnly) : AnyLabelStyle(.titleAndIcon))
                .keyboardShortcut("r", modifiers: .command)
                .help("⌘R · 在屏幕上拖出推流区域，按住 ⇧ 锁定副屏比例")
                .transition(.move(edge: .leading).combined(with: .opacity))
                Button(action: model.useWholeDisplay) {
                    Label("整块屏幕", systemImage: "rectangle.dashed")
                }
                .labelStyle(compact ? AnyLabelStyle(.iconOnly) : AnyLabelStyle(.titleAndIcon))
                .help("推流「区域」设置中所选显示器的完整画面")
                .transition(.move(edge: .leading).combined(with: .opacity))
            }
            if model.mode == .region {
                Spacer(minLength: 0)
            }
            Button(action: model.toggle) {
                HStack(spacing: 8) {
                    if model.phase == .starting || model.phase == .stopping {
                        ProgressView().controlSize(.small).tint(.white)
                            .transition(.scale.combined(with: .opacity))
                    } else {
                        Image(systemName: model.isActive ? "stop.fill" : "play.fill")
                            .contentTransition(.symbolEffect(.replace.downUp))
                    }
                    Text(buttonTitle).contentTransition(.interpolate)
                }
                .font(.headline)
                .frame(minWidth: compact ? 120 : 150)
                .animation(.smooth(duration: 0.3), value: model.phase)
            }
            .buttonStyle(.borderedProminent)
            .tint(model.isActive ? .red : .accentColor)
            .disabled(model.phase == .stopping || (model.mode == .region && model.region == nil && !model.isActive))
            .keyboardShortcut(.return, modifiers: .command)
            .help("⌘↩")
    }

    private var buttonTitle: String {
        switch model.phase {
        case .idle: return "开始推流"
        case .starting: return "正在连接…"
        case .streaming: return "停止推流"
        case .stopping: return "正在停止…"
        }
    }
}

/// Backlight, plus the settings saved on the display (firmware with `GET_CONFIG`/`SET_CONFIG`).
private struct DeviceSettingsSection: View {
    @EnvironmentObject private var model: AppModel
    private static let idlePresets = [0, 5, 10, 30, 60, 300, 600]

    var body: some View {
        Section {
            LabeledContent("背光") {
                HStack(spacing: 8) {
                    Slider(value: Binding(get: { model.brightness }, set: { model.brightness = $0.rounded() }),
                           in: 0...100) { editing in
                        if !editing { model.applyBrightness() }
                    }
                    .labelsHidden()
                    Text("\(Int(model.brightness))%")
                        .monospacedDigit()
                        .foregroundStyle(.secondary)
                        .frame(width: 38, alignment: .trailing)
                }
            }
            if let info = model.info, info.configurable {
                Picker("刷新率", selection: Binding(
                    get: { info.configuredRefreshHz ?? info.refreshHz ?? TDOF.mirrorRefreshHz },
                    set: { model.setRefreshRate($0) }
                )) {
                    ForEach(TDOF.refreshModes.keys.sorted(), id: \.self) { hz in
                        Text("\(hz) Hz").tag(hz)
                    }
                }
                if info.refreshPending {
                    LabeledContent {
                        Button("重启副屏") { model.restartDisplay() }
                            .disabled(model.isActive || model.probing)
                            .help(model.isActive ? "停止推流后再重启副屏" : "副屏重启约需几秒")
                    } label: {
                        Text("尚未生效")
                        Text("当前 \(info.refreshHz ?? 0) Hz")
                    }
                }
                Picker("待机", selection: Binding(
                    get: { (info.idleTimeoutMs ?? 5000) / 1000 },
                    set: { model.setIdleTimeout(seconds: $0) }
                )) {
                    let current = (info.idleTimeoutMs ?? 5000) / 1000
                    ForEach(Self.idlePresets.contains(current) ? Self.idlePresets : (Self.idlePresets + [current]).sorted(),
                            id: \.self) { seconds in
                        Text(Self.idleTitle(seconds)).tag(seconds)
                    }
                }
                .help("停止推流后，副屏经过这么久回到状态页")
            }
        } header: {
            Text("副屏设置")
        } footer: {
            if model.info?.configurable == true {
                Text("整屏镜像建议 48 Hz。刷新率保存在副屏上，重启副屏后生效。")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
        }
        .disabled(model.applyingSetting)
    }

    private static func idleTitle(_ seconds: Int) -> String {
        switch seconds {
        case 0: return "从不"
        case ..<60: return "\(seconds) 秒"
        case let s where s % 60 == 0: return "\(s / 60) 分钟"
        default: return "\(seconds) 秒"
        }
    }
}

private struct BannerView: View {
    let banner: AppModel.Banner
    let close: () -> Void

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: icon).foregroundStyle(tint)
            VStack(alignment: .leading, spacing: 4) {
                Text(banner.text).textSelection(.enabled)
                if let link = banner.link {
                    Link(link.title, destination: link.url)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            Button(action: close) { Image(systemName: "xmark") }.buttonStyle(.borderless)
        }
        .padding(12)
        .background(tint.opacity(0.12), in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(tint.opacity(0.35)))
    }

    private var tint: Color {
        switch banner.kind {
        case .info: return .teal
        case .warning: return .orange
        case .error: return .red
        }
    }

    private var icon: String {
        switch banner.kind {
        case .info: return "info.circle.fill"
        case .warning: return "exclamationmark.triangle.fill"
        case .error: return "xmark.octagon.fill"
        }
    }
}

private struct PictureSection: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        Section("画面") {
            Picker("方向", selection: $model.settings.rotation) {
                Text("0° 横屏").tag(0)
                Text("90° 竖屏").tag(90)
                Text("180°").tag(180)
                Text("270°").tag(270)
            }
            .pickerStyle(.segmented)
            .disabled(model.isActive && model.mode == .virtualDisplay)
            .help("副屏的安装方向。扩展显示器模式需停止后再改。")
            Picker("适配", selection: $model.settings.fit) {
                Text("完整显示").tag(Fit.contain)
                Text("填满裁切").tag(Fit.cover)
            }
            .pickerStyle(.segmented)
            LabeledContent("帧率上限") {
                HStack {
                    Slider(value: Binding(get: { model.settings.fps }, set: { model.settings.fps = $0.rounded() }),
                           in: 1...60)
                    Text("\(Int(model.settings.fps)) FPS").monospacedDigit().frame(width: 56, alignment: .trailing)
                }
            }
        }
    }
}

private struct VirtualSection: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        Section {
            Picker("目标", selection: $model.virtualTarget) {
                Text("新建虚拟显示器").tag(CGDirectDisplayID?.none)
                ForEach(model.screens) { Text($0.summary).tag(CGDirectDisplayID?.some($0.id)) }
            }
            .disabled(model.isActive)
        } header: {
            Text("扩展显示器")
        } footer: {
            Text("新建的虚拟显示器与副屏同尺寸，停止推流后自动移除。可在「系统设置 › 显示器」中调整它的位置。")
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
    }
}

private struct RegionSection: View {
    @EnvironmentObject private var model: AppModel
    @State private var zoomText = ""

    var body: some View {
        Section("区域") {
            Picker("显示器", selection: $model.regionDisplay) {
                ForEach(model.screens) { Text($0.summary).tag(CGDirectDisplayID?.some($0.id)) }
            }
            LabeledContent("区域") {
                Text(regionText).monospacedDigit().foregroundStyle(.secondary)
            }
            if model.settings.unlimitedZoom {
                LabeledContent("缩放") {
                    TextField("倍数", value: $model.settings.zoom, format: .number.precision(.significantDigits(1...6)))
                        .multilineTextAlignment(.trailing)
                        .frame(width: 120)
                }
            } else {
                LabeledContent("缩放") {
                    HStack {
                        Slider(value: $model.settings.zoom, in: StreamSettings.zoomRange) {
                            EmptyView()
                        } minimumValueLabel: {
                            Text("¼×").foregroundStyle(.secondary)
                        } maximumValueLabel: {
                            Text("4×").foregroundStyle(.secondary)
                        }
                        Text(String(format: "%.2f×", model.settings.zoom))
                            .monospacedDigit()
                            .frame(width: 52, alignment: .trailing)
                    }
                }
            }
            Toggle(isOn: Binding(
                get: { model.settings.unlimitedZoom },
                set: { on in
                    var s = model.settings
                    s.unlimitedZoom = on
                    if !on { s.zoom = min(max(s.zoom, StreamSettings.zoomRange.lowerBound), StreamSettings.zoomRange.upperBound) }
                    model.settings = s
                }
            )) {
                Text("不限缩放")
                Text("默认 0.25–4×，打开后可输入任意倍数")
            }
        }
    }

    private var regionText: String {
        guard let r = model.region else { return "未选择" }
        return "\(Int(r.width))×\(Int(r.height)) @ (\(Int(r.minX)), \(Int(r.minY)))"
    }
}

// MARK: - Preview

struct PanelPreview: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        GeometryReader { geo in
            let canvas = model.preview?.canvas ?? model.logicalSize
            let scale = min((geo.size.width - 14) / CGFloat(canvas.width), (geo.size.height - 14) / CGFloat(canvas.height))
            let size = CGSize(width: CGFloat(canvas.width) * scale, height: CGFloat(canvas.height) * scale)
            ZStack {
                RoundedRectangle(cornerRadius: 10)
                    .fill(Color(white: 0.04))
                    .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(.white.opacity(0.12)))
                    .frame(width: size.width + 14, height: size.height + 14)
                    .shadow(color: .black.opacity(0.35), radius: 12, y: 6)
                ZStack(alignment: .topLeading) {
                    Color.black
                    if let frame = model.preview {
                        let p = frame.placement
                        Image(decorative: frame.image, scale: 1)
                            .resizable()
                            .interpolation(.medium)
                            .frame(width: CGFloat(p.width) * scale, height: CGFloat(p.height) * scale)
                            .offset(x: CGFloat(p.x) * scale, y: CGFloat(p.y) * scale)
                            .transition(.opacity.animation(.easeOut(duration: 0.4)))
                    } else {
                        Grid(step: max(12, min(size.width, size.height) / 6))
                        if model.mode == .region && model.region == nil && !model.isActive {
                            Button(action: model.pickRegion) {
                                Label("框选推流区域", systemImage: "crop")
                                    .font(.title3.weight(.semibold))
                                    .padding(.horizontal, 8)
                            }
                            .buttonStyle(.borderedProminent)
                            .controlSize(.extraLarge)
                            .frame(width: size.width, height: size.height)
                            .transition(.scale(scale: 0.9).combined(with: .opacity))
                        } else {
                            VStack(spacing: 6) {
                                if model.isActive {
                                    ProgressView().controlSize(.small)
                                }
                                Text(model.isActive ? "等待画面…" : "未在推流")
                                Text("\(canvas.width) × \(canvas.height)")
                                    .font(.caption)
                                    .monospacedDigit()
                                    .contentTransition(.numericText())
                            }
                            .foregroundStyle(.secondary)
                            .frame(width: size.width, height: size.height)
                            .transition(.opacity)
                        }
                    }
                }
                .frame(width: size.width, height: size.height)
                .clipShape(RoundedRectangle(cornerRadius: 3))
                .background(PreviewAnchor { model.previewAnchor = $0 })
            }
            .frame(width: geo.size.width, height: geo.size.height)
            .overlay(alignment: .topLeading) {
                if model.phase == .streaming {
                    Label {
                        Text("LIVE")
                    } icon: {
                        Image(systemName: "circle.fill").symbolEffect(.pulse, options: .repeating)
                    }
                        .font(.caption.weight(.bold))
                        .padding(.horizontal, 9).padding(.vertical, 4)
                        .background(.red, in: Capsule())
                        .foregroundStyle(.white)
                        .padding(.leading, (geo.size.width - size.width) / 2 + 6)
                        .padding(.top, (geo.size.height - size.height) / 2 + 6)
                        .transition(.scale(scale: 0.6, anchor: .topLeading).combined(with: .opacity))
                }
            }
            .overlay(alignment: .bottomTrailing) {
                if model.phase == .streaming {
                    Text(String(format: "%.1f FPS · %@ 帧", model.stats.fps,
                                model.stats.frames.formatted()))
                        .font(.caption.monospacedDigit())
                        .contentTransition(.numericText())
                        .animation(.snappy(duration: 0.25), value: model.stats.frames)
                        .padding(.horizontal, 9).padding(.vertical, 4)
                        .background(.black.opacity(0.65), in: Capsule())
                        .foregroundStyle(.white)
                        .padding(.trailing, (geo.size.width - size.width) / 2 + 6)
                        .padding(.bottom, (geo.size.height - size.height) / 2 + 6)
                        .transition(.scale(scale: 0.6, anchor: .bottomTrailing).combined(with: .opacity))
                }
            }
            .animation(.spring(response: 0.45, dampingFraction: 0.8), value: model.phase)
            .animation(.smooth(duration: 0.3), value: model.preview == nil)
        }
    }
}

private struct Grid: View {
    let step: CGFloat

    var body: some View {
        Canvas { context, size in
            var path = Path()
            var x = step
            while x < size.width {
                path.move(to: CGPoint(x: x, y: 0))
                path.addLine(to: CGPoint(x: x, y: size.height))
                x += step
            }
            var y = step
            while y < size.height {
                path.move(to: CGPoint(x: 0, y: y))
                path.addLine(to: CGPoint(x: size.width, y: y))
                y += step
            }
            context.stroke(path, with: .color(.white.opacity(0.06)), lineWidth: 1)
        }
    }
}

// MARK: - Menu bar

struct MenuContent: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        Text(model.phase == .streaming ? (model.connected ? String(format: "推流中 · %.1f FPS", model.stats.fps)
                                                          : "副屏已断开，等待重新连接…")
             : (model.info == nil ? "副屏未连接" : "副屏已连接 · 空闲"))
        Divider()
        Button(model.isActive ? "停止推流" : "开始\(model.mode.title)推流", action: model.toggle)
            .disabled(model.phase == .stopping)
        if model.mode == .region {
            Button("框选区域…", action: model.pickRegion)
        }
        Divider()
        Button("打开 Trofeo Stream") {
            openWindow(id: "main")
            NSApp.activate(ignoringOtherApps: true)
        }
        Button("退出") { NSApp.terminate(nil) }
            .keyboardShortcut("q")
    }
}

/// Switch label styles without changing view identity.
private struct AnyLabelStyle: LabelStyle {
    private let make: (Configuration) -> AnyView

    init<S: LabelStyle>(_ style: S) {
        make = { AnyView(style.makeBody(configuration: $0)) }
    }

    func makeBody(configuration: Configuration) -> some View { make(configuration) }
}

/// Hands the preview's backing NSView to the model, which reads its screen position when needed.
private struct PreviewAnchor: NSViewRepresentable {
    let found: (NSView) -> Void

    func makeNSView(context: Context) -> NSView {
        let view = NSView()
        DispatchQueue.main.async { found(view) }
        return view
    }

    func updateNSView(_ nsView: NSView, context: Context) {}
}
