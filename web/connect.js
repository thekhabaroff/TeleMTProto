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
  const defaultY = top+pageHeight*.89
  const dx = width/2-(x+bw*factor/2)
  const dy = defaultY-(y+bh*factor/2)
  // Older editors scaled around the top left, but recorded the center
  // using the unscaled size. Recover only the corresponding diagonal drift.
  const drift = custom && model.repairButton!==false && dx>1 && dx<pageWidth*.1 && dy>0 &&
    Math.abs(dy-dx*bh/bw)<Math.max(1,pageHeight*.005)
  const standard = !custom || drift
  const button = {
    x: standard ? (width-bw*factor)/2 : x,
    y: standard ? Math.min(top+pageHeight-bh*factor,defaultY-bh*factor/2) : y,
    scale: factor
  }
  const bar = model.indicator
  if (bar && (standard || (Math.abs(dx)<1 && Math.abs(dy)<1))) {
    const minY = bar.bottom+Math.min(8,pageHeight*.012)
    if (Math.abs(bar.centerX-width/2)<1 && minY<defaultY) {
      button.scale = Math.min(factor,(top+pageHeight-minY)/bh)
      button.x = (width-bw*button.scale)/2
      button.y = Math.max(minY,defaultY-bh*button.scale/2)
    }
  }
  return {width,height,unit,pageWidth,pageHeight,left,top,scale,viewportWidth,viewportHeight,button}
}

// DOM measurements include any previous viewport scale, even on resize.
function connectIndicatorBounds(canvas, indicator) {
  if (!indicator) return null
  const scale = Number(canvas.dataset.telemtprotoScale)||1
  const bounds = canvas.getBoundingClientRect(), bar = indicator.getBoundingClientRect()
  return {centerX:(bar.left+bar.width/2-bounds.left)/scale, bottom:(bar.bottom-bounds.top)/scale}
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

// The desktop design is scaled as a whole. Keep its button usable on phones.
function fitMobileConnectButton(viewport, canvas, button, indicator, layout, minHeight) {
  if (!button || !button.offsetWidth || !button.offsetHeight || !layout.scale) return
  const scale = layout.scale, canvasRect = canvas.getBoundingClientRect()
  const rect = button.getBoundingClientRect()
  const oldScale = rect.width / (button.offsetWidth * scale)
  const factor = Math.min(layout.pageWidth * .9 / button.offsetWidth,
                          Math.max(oldScale, minHeight / (button.offsetHeight * scale)))
  const oldCenter = (rect.left + rect.width / 2 - canvasRect.left) / scale
  const x = Math.max(layout.left, Math.min(layout.left + layout.pageWidth - button.offsetWidth * factor,
                                        oldCenter - button.offsetWidth * factor / 2))
  let y = (rect.top - canvasRect.top) / scale
  if (indicator) {
    const bar = indicator.getBoundingClientRect()
    y = Math.max(y, (bar.bottom - canvasRect.top + 8) / scale)
  }
  button.style.left = x + 'px'
  button.style.top = y + 'px'
  button.style.transformOrigin = 'top left'
  button.style.transform = 'scale(' + factor + ')'
  const bottom = y + button.offsetHeight * factor + 8 / scale
  if (bottom > layout.top + layout.pageHeight) {
    canvas.style.setProperty('overflow', 'visible', 'important')
    viewport.style.height = (bottom - layout.top) * scale + 'px'
  }
}
