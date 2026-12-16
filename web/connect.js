// Coordinates are in the saved design space. Only the 19:9 guide area is public.
function computeLayout(model, viewport) {
  const width = Math.max(1, Number(model.width) || 1600)
  const height = Math.max(1, Number(model.height) || 900)
  const viewportWidth = Math.max(1, Number(viewport.width) || width)
  const viewportHeight = Math.max(1, Number(viewport.height) || height)
  const unit = Math.min(width/19, height/9)
  const pageWidth = unit*19, pageHeight = unit*9
  const left = (width-pageWidth)/2, top = (height-pageHeight)/2
  const scale = Math.min(viewportWidth/pageWidth, viewportHeight/pageHeight)
  const point = model.objects?.button || {}
  const custom = Number.isFinite(point.x) && Number.isFinite(point.y) && point.x!==-1 && point.y!==-1
  const bw = Number(model.buttonWidth)||188, bh = Number(model.buttonHeight)||46
  const factor = Math.min(Number(point.scale)||1, pageWidth/bw, pageHeight/bh)
  // Older saves only store top-left coordinates. Newer saves include the
  // center so fonts with a different intrinsic width do not shift the button.
  const x = Number.isFinite(point.cx) ? point.cx*width-bw*factor/2 : point.x
  const y = Number.isFinite(point.cy) ? point.cy*height-bh*factor/2 : point.y
  const button = {
    x: custom ? x : (width-bw*factor)/2,
    y: custom ? y : top+Math.min(pageHeight-bh*factor, pageHeight*.89-bh*factor/2),
    scale: factor
  }
  return {width,height,unit,pageWidth,pageHeight,left,top,scale,viewportWidth,viewportHeight,button}
}

function fitConnectCanvas(viewport, canvas, model, size) {
  const layout = computeLayout(model, size)
  const {pageWidth,pageHeight,scale,left,top} = layout
  viewport.style.width = pageWidth*scale+'px'
  viewport.style.height = pageHeight*scale+'px'
  canvas.style.left = -left*scale+'px'
  canvas.style.top = -top*scale+'px'
  canvas.style.transformOrigin = 'top left'
  canvas.style.transform = 'scale('+scale+')'
  canvas.dataset.telemtprotoScale = String(scale)
  return layout
}
