/* 在评估宿主就绪后传入节点树和读取接口。视口与矩形使用同一坐标单位。
 * adapter = {root, viewport:[width,height], rect(node), handlers(node), children(node)}
 * 可选 handlerNames、tag(node)、className(node) 和 send(line)。 */
function emitInteractivityReceipt(stateId, adapter) {
  var send = adapter.send || function (line) { console.error(line) }
  var HANDLERS = adapter.handlerNames || ['tap', 'click', 'longpress', 'longtap']
  var MAX_LINE = 2800                                    // logcat 单行有长度上限，留余量
  var diag = function (status) {
    send('[INTERACTIVITY_PROBE_DIAG] ' + JSON.stringify({ stateId: stateId, status: status }))
  }
  var emit = function (elements, viewport) {
    var per = Math.max(1, Math.floor(MAX_LINE / 160)), parts = []
    for (var i = 0; i < elements.length; i += per) parts.push(elements.slice(i, i + per))
    for (var k = 0; k < parts.length; k++) {
      var rec = { stateId: stateId, source: 'node-tree', coordinateSpace: adapter.coordinateSpace || 'page-px',
        rectFormat: 'xywh', boundsUnit: adapter.boundsUnit || adapter.unit, rotation: adapter.rotation, captureSpace: adapter.captureSpace,
        viewport: viewport, part: k + 1, elements: parts[k] }
      var tag = parts.length > 1 ? '[INTERACTIVITY_RECEIPT ' + (k + 1) + '/' + parts.length + '] ' : '[INTERACTIVITY_RECEIPT] '
      send(tag + JSON.stringify(rec))
    }
  }
  var collect = function (root) {
    var rectOf = adapter.rect, elements = [], withHandler = 0
    if (!rectOf) return diag('NO_RECT_API')
    var walk = function (node, depth) {
      if (!node || depth > 200) return
      var names = adapter.handlers(node) || []
      var handler = names.filter(function (n) { return HANDLERS.indexOf(n) >= 0 })
      if (handler.length) {
        withHandler += 1
        try {
          var r = rectOf(node)
          var x = r && (r.left == null ? r.x : r.left), y = r && (r.top == null ? r.y : r.top)
          if (r && [x, y, r.width, r.height].every(Number.isFinite) && r.width > 0 && r.height > 0) {
            elements.push({ rect: [x, y, r.width, r.height], handler: handler[0],
              tag: adapter.tag ? adapter.tag(node) : null, 'class': adapter.className ? adapter.className(node) : null })
          }
        } catch (e) { /* 单个节点取矩形失败：跳过，不中断整棵树的导出 */ }
      }
      var kids = adapter.children(node) || []
      for (var i = 0; i < kids.length; i++) walk(kids[i], depth + 1)
    }
    walk(root, 0)
    if (!withHandler) return diag('NO_HANDLER_NODES')
    if (!elements.length) return diag('NO_RENDERED_HANDLER_NODES')
    var viewport = adapter.viewport
    if (!viewport || !(viewport[0] > 0 && viewport[1] > 0)) return diag('NO_VIEWPORT')
    emit(elements, viewport)
  }
  try {
    var own = adapter.root
    if (own) return collect(own)
    diag('NO_PAGE_NODE')
  } catch (e) { diag('ENTRY_ERROR') }
}
