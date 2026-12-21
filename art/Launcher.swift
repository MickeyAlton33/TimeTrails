// A small menu bar controller for the local editor. No background login service.
import AppKit
import Foundation

func writeIcon(_ path: String) throws {
    for side in [16, 32, 128, 256, 512] {
        for scale in [1, 2] {
            let px = side * scale
            let size = NSSize(width: px, height: px)
            let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px,
                bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
            NSGraphicsContext.saveGraphicsState()
            NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
            let m = NSAffineTransform()
            m.scale(by: CGFloat(px)/1024)
            m.concat()
            let rect = NSBezierPath(roundedRect: NSRect(x: 63,y: 63,width: 898,height: 898),
                xRadius: 212,yRadius: 212)
            NSGradient(starting: NSColor(srgbRed: 0.09,green: 0.19,blue: 0.22,alpha: 1),
                       ending: NSColor(srgbRed: 0.035,green: 0.041,blue: 0.068,alpha: 1))!.draw(in: rect,angle: -48)
            let rotate = NSAffineTransform()
            rotate.translateX(by: 512,yBy: 512)
            rotate.rotate(byDegrees: 27)
            rotate.concat()
            let n = px<48 ? 3 : 6
            for i in 0..<n {
                let u=CGFloat(i)/CGFloat(n-1)
                let curve=NSBezierPath(ovalIn: NSRect(x: -302 + 308*u,y: -278,width: 296,height: 556))
                NSColor(srgbRed: 0.25+0.74*u,green: 0.9-0.23*u,blue: 0.86-0.36*u,alpha: 1).setStroke()
                curve.lineWidth=px<48 ? 49 : 22
                curve.stroke()
            }
            NSGraphicsContext.restoreGraphicsState()
            bitmap.size=size
            let name="icon_\(side)x\(side)" + (scale==2 ? "@2x" : "") + ".png"
            try bitmap.representation(using: .png,properties: [:])!.write(to: URL(fileURLWithPath:path).appendingPathComponent(name))
        }
    }
}

final class Host: NSObject, NSApplicationDelegate {
    let child=Process()
    let stream=Pipe()
    let root=Bundle.main.bundleURL.deletingLastPathComponent()
    let status=NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    var link: URL?
    var stopping=false
    func applicationDidFinishLaunching(_ notification:Notification) {
        status.button?.title="Time Trails"
        let menu=NSMenu()
        for (name,action) in [("Open Studio",#selector(showPlayer)),("Show Exports",#selector(exports)),("Quit Time Trails",#selector(quit))] {
            let item=NSMenuItem(title:name,action:action,keyEquivalent:"")
            item.target=self
            menu.addItem(item)
        }
        status.menu=menu
        child.executableURL=root.appendingPathComponent(".venv/bin/python")
        child.arguments=["-u","run.py","studio"]
        child.currentDirectoryURL=root
        var env=ProcessInfo.processInfo.environment
        env["PATH"]="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:"+(env["PATH"] ?? "")
        env["TIME_TRAILS_APP"]="1"
        child.environment=env
        child.standardOutput=stream
        stream.fileHandleForReading.readabilityHandler={ file in
            let data=file.availableData
            guard !data.isEmpty else {file.readabilityHandler=nil;return}
            guard let text=String(data:data,encoding:.utf8),
                  let first=text.split(separator:" ").first,
                  let url=URL(string:String(first)),url.host=="127.0.0.1",url.scheme=="http" else { return }
            DispatchQueue.main.async {self.link=url;self.showPlayer()}
        }
        child.terminationHandler={ _ in DispatchQueue.main.async {if !self.stopping {self.failed()}} }
        do {try child.run()} catch {failed()}
    }
    @objc func showPlayer() {
        guard let url=link else {return}
        let chrome=URL(fileURLWithPath:"/Applications/Google Chrome.app")
        if FileManager.default.fileExists(atPath:chrome.path) {
            NSWorkspace.shared.open([url],withApplicationAt:chrome,configuration:.init()) { _,error in
                if error != nil {NSWorkspace.shared.open(url)}
            }
        } else {NSWorkspace.shared.open(url)}
    }
    @objc func exports() {
        let location=root.appendingPathComponent("runs/exports")
        try? FileManager.default.createDirectory(at:location,withIntermediateDirectories:true)
        NSWorkspace.shared.open(location)
    }
    @objc func quit() {
        stopping=true
        NSApp.terminate(nil)
    }
    func failed(){
        if stopping {return}
        stopping=true
        let alert=NSAlert()
        alert.messageText="The local editor stopped."
        alert.informativeText="Keep Time Trails.app in its project folder. Run setup.command and open the app again."
        alert.runModal()
        quit()
    }
    func applicationShouldHandleReopen(_ sender:NSApplication,hasVisibleWindows flag:Bool)->Bool {
        showPlayer()
        return false
    }
    func applicationWillTerminate(_ notification:Notification){
        stopping=true
        if child.isRunning {child.terminate()}
    }
}
if CommandLine.arguments.count==3 && CommandLine.arguments[1]=="--icons" {
    try writeIcon(CommandLine.arguments[2])
} else {
    let app=NSApplication.shared
    app.setActivationPolicy(.accessory)
    let host=Host()
    app.delegate=host
    app.run()
}
