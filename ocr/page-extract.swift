import Foundation
import PDFKit
import AppKit
let a=CommandLine.arguments
guard a.count==5,let i=Int(a[2]),i>0,let scale=Double(a[3]),scale>0,let doc=PDFDocument(url:URL(fileURLWithPath:a[1])),let page=doc.page(at:i-1) else {fatalError("invalid input")}
let dest=URL(fileURLWithPath:a[4])
let r=page.bounds(for:.mediaBox), factor=scale/max(r.width,r.height)
let img=page.thumbnail(of:NSSize(width:r.width*factor,height:r.height*factor),for:.mediaBox)
guard let t=img.tiffRepresentation,let b=NSBitmapImageRep(data:t),let png=b.representation(using:.png,properties:[:]) else {fatalError("render")}
try png.write(to:dest,options:.withoutOverwriting)
let payload:[String:Any]=["pdf_page":i,"pdf_pages":doc.pageCount,"text":page.string ?? "","width":b.pixelsWide,"height":b.pixelsHigh,"mediabox":[r.minX,r.minY,r.width,r.height],"rotation":page.rotation]
let data=try JSONSerialization.data(withJSONObject:payload,options:[.sortedKeys])
FileHandle.standardOutput.write(data)
