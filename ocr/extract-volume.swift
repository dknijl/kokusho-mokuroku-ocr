import Foundation
import PDFKit
guard CommandLine.arguments.count==2,let doc=PDFDocument(url:URL(fileURLWithPath:CommandLine.arguments[1])) else {fatalError("invalid PDF")}
for i in 0..<doc.pageCount {
    try autoreleasepool {
        guard let page=doc.page(at:i) else {fatalError("missing PDF page")}
        let r=page.bounds(for:.mediaBox)
        let row:[String:Any]=["page":i+1,"text":page.string ?? "","mediabox":[r.minX,r.minY,r.width,r.height],"rotation":page.rotation]
        let d=try JSONSerialization.data(withJSONObject:row,options:[.sortedKeys,.withoutEscapingSlashes])
        FileHandle.standardOutput.write(d)
        FileHandle.standardOutput.write(Data([10]))
    }
}
