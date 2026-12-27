/* 冻结回放适配器。传入 runId、stateId、channel、functionLabel、records、
 * normalizations。评估宿主在发起请求前调用 globalThis.__x2xReplay.install()，
 * 确认回放通道已接管，渲染完成后调用 globalThis.__x2xReplay.ready()。 */
(function (config) {
  try {
    var g = globalThis;
    if (g.__x2xReplay) return;
    var started = Date.now(), seq = 0, busy = false, installed = false;
    var CHUNK = Number.isInteger(config.chunkChars) && config.chunkChars > 0 ? config.chunkChars : 440;
    var state = { disabled: true, disabledReason: null, index: null, hookOk: false };
    if (config.freeze) {
      g.__X2X_EVAL_FREEZE__ = 1;
      attempt(function () { send('[EVAL_ANIM] ' + JSON.stringify({ frozen: true, source: 'replay-adapter-config' })); });
    }
    function attempt(fn) { try { return fn(); } catch (_) { return undefined; } }
    function send(text) {
      if (typeof config.send === 'function') { attempt(function () { config.send(text); }); return; }
      if (g.console && typeof g.console.error === 'function') attempt(function () { g.console.error(text); });
    }
    function emit(phase, summary) {
      if (busy) return;
      busy = true;
      try {
        if (seq >= 2000) return;
        var event = { version: 1, runId: config.runId, seq: ++seq, phase: phase,
          elapsedMs: Math.max(0, Date.now() - started), summary: summary || {} };
        if (config.stateId) event.stateId = config.stateId;
        var serialized = JSON.stringify(event);
        var count = Math.ceil(serialized.length / CHUNK);
        for (var part = 0; part < count; part++)
          send((config.fragmentMarker || '[REPLAY_PART]') + ' ' + JSON.stringify({ runId: config.runId, seq: event.seq, part: part, count: count,
            chunk: serialized.slice(part * CHUNK, (part + 1) * CHUNK) }));
      } catch (_) { /* transport failure must never alter replay behavior */ }
      finally { busy = false; }
    }
    function utf8Binary(text) { return unescape(encodeURIComponent(text)); }
    function sha256Hex(text) {
      var binary = utf8Binary(text), bytes = [];
      for (var i = 0; i < binary.length; i++) bytes.push(binary.charCodeAt(i) & 0xff);
      var K = [0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
        0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
        0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
        0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
        0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
        0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
        0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
        0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2];
      var H = [0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19];
      var length = bytes.length;
      bytes.push(0x80);
      while (bytes.length % 64 !== 56) bytes.push(0);
      var bits = length * 8, high = Math.floor(bits / 4294967296), low = bits >>> 0;
      for (var b = 3; b >= 0; b--) bytes.push((high >>> (b * 8)) & 0xff);
      for (b = 3; b >= 0; b--) bytes.push((low >>> (b * 8)) & 0xff);
      var w = new Array(64);
      for (var block = 0; block < bytes.length; block += 64) {
        for (var t = 0; t < 16; t++) w[t] = (bytes[block + t * 4] << 24) | (bytes[block + t * 4 + 1] << 16) | (bytes[block + t * 4 + 2] << 8) | bytes[block + t * 4 + 3];
        for (t = 16; t < 64; t++) {
          var x = w[t - 15], y = w[t - 2];
          var s0 = ((x >>> 7) | (x << 25)) ^ ((x >>> 18) | (x << 14)) ^ (x >>> 3);
          var s1 = ((y >>> 17) | (y << 15)) ^ ((y >>> 19) | (y << 13)) ^ (y >>> 10);
          w[t] = (w[t - 16] + s0 + w[t - 7] + s1) | 0;
        }
        var a = H[0], bb = H[1], c = H[2], d = H[3], e = H[4], f = H[5], gg = H[6], h = H[7];
        for (t = 0; t < 64; t++) {
          var S1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7));
          var ch = (e & f) ^ (~e & gg);
          var temp1 = (h + S1 + ch + K[t] + w[t]) | 0;
          var S0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10));
          var maj = (a & bb) ^ (a & c) ^ (bb & c);
          var temp2 = (S0 + maj) | 0;
          h = gg; gg = f; f = e; e = (d + temp1) | 0; d = c; c = bb; bb = a; a = (temp1 + temp2) | 0;
        }
        H[0] = (H[0] + a) | 0; H[1] = (H[1] + bb) | 0; H[2] = (H[2] + c) | 0; H[3] = (H[3] + d) | 0;
        H[4] = (H[4] + e) | 0; H[5] = (H[5] + f) | 0; H[6] = (H[6] + gg) | 0; H[7] = (H[7] + h) | 0;
      }
      var out = '';
      for (i = 0; i < 8; i++) { var hex = (H[i] >>> 0).toString(16); out += '00000000'.slice(hex.length) + hex; }
      return out;
    }
    function hasLoneSurrogate(value) {
      for (var i = 0; i < value.length; i++) {
        var code = value.charCodeAt(i);
        if (code >= 0xD800 && code <= 0xDBFF) {
          var next = value.charCodeAt(i + 1);
          if (!(next >= 0xDC00 && next <= 0xDFFF)) return true;
          i++;
        } else if (code >= 0xDC00 && code <= 0xDFFF) return true;
      }
      return false;
    }
    // Canonical serialization mirrors scripts/replay_bundle.py for JSON-round-tripped values.
    function compareKeys(a, b) {
      var i = 0, j = 0;
      while (i < a.length && j < b.length) {
        var ca = a.codePointAt(i), cb = b.codePointAt(j);
        if (ca !== cb) return ca < cb ? -1 : 1;
        i += ca > 0xFFFF ? 2 : 1;
        j += cb > 0xFFFF ? 2 : 1;
      }
      if (i < a.length) return 1;
      if (j < b.length) return -1;
      return 0;
    }
    function numberText(value) {
      if (!isFinite(value)) return null;
      if (Number.isInteger(value) && Math.abs(value) < 1e21) return String(value);
      var match = /^(-?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:e([+-]?\d+))?$/.exec(String(value));
      if (!match) return null;
      var sign = match[1], intPart = match[2] === undefined ? '' : match[2], fraction = match[3] === undefined ? (match[4] === undefined ? '' : match[4]) : match[3];
      var exponent = match[5] === undefined ? 0 : Number(match[5]);
      var concatenated = intPart + fraction;
      var first = concatenated.search(/[1-9]/);
      if (first < 0) return sign + '0.0';
      var significant = concatenated.slice(first).replace(/0+$/, '') || '0';
      var trailing = concatenated.slice(first).length - significant.length;
      var k = trailing + exponent - fraction.length + significant.length - 1;
      if (k >= -4 && k <= 15) {
        if (k < 0) return sign + '0.' + new Array(-k).join('0') + significant;
        if (significant.length <= k + 1) return sign + significant + new Array(k + 2 - significant.length).join('0') + '.0';
        return sign + significant.slice(0, k + 1) + '.' + significant.slice(k + 1);
      }
      var mantissa = significant.length === 1 ? significant : significant[0] + '.' + significant.slice(1);
      var exponentText = (k < 0 ? 'e-' : 'e+') + (Math.abs(k) < 10 ? '0' : '') + Math.abs(k);
      return sign + mantissa + exponentText;
    }
    function canonicalText(value, depth) {
      if (value === null) return 'null';
      var type = typeof value;
      if (type === 'boolean') return value ? 'true' : 'false';
      if (type === 'number') { var text = numberText(value); if (text === null) return null; return text; }
      if (type === 'string') return hasLoneSurrogate(value) ? null : JSON.stringify(value);
      if (depth >= 512) return null;
      if (Array.isArray(value)) {
        var items = [];
        for (var i = 0; i < value.length; i++) { var item = canonicalText(value[i], depth + 1); if (item === null) return null; items.push(item); }
        return '[' + items.join(',') + ']';
      }
      if (type === 'object') {
        var keys = Object.keys(value);
        for (i = 0; i < keys.length; i++) if (hasLoneSurrogate(keys[i])) return null;
        keys.sort(compareKeys);
        var parts = [];
        for (i = 0; i < keys.length; i++) {
          var rendered = canonicalText(value[keys[i]], depth + 1);
          if (rendered === null) return null;
          parts.push(JSON.stringify(keys[i]) + ':' + rendered);
        }
        return '{' + parts.join(',') + '}';
      }
      return null;
    }
    // Normalization shared verbatim with the recorder probe; see that file for semantics.
    function plain(value, depth) {
      var type = typeof value;
      if (value === undefined || type === 'function' || type === 'symbol') return { skip: true };
      if (type === 'bigint') return { fail: 'BIGINT_NOT_REPRESENTABLE' };
      if (value === null) return { value: null };
      if (type === 'number') return isFinite(value) ? { value: value } : { fail: 'NON_FINITE_NUMBER' };
      if (type === 'boolean') return { value: value };
      if (type === 'string') return hasLoneSurrogate(value) ? { fail: 'LONE_SURROGATE' } : { value: value };
      if (depth >= 64) return { fail: 'DEPTH_EXCEEDED' };
      if (Array.isArray(value)) {
        var items = [];
        for (var i = 0; i < value.length; i++) {
          var item = plain(value[i], depth + 1);
          if (item.fail) return item;
          items.push(item.skip ? null : item.value);
        }
        return { value: items };
      }
      if (type === 'object') {
        var result = {}, names = Object.keys(value);
        for (var j = 0; j < names.length; j++) {
          var key = names[j], read;
          try { read = plain(value[key], depth + 1); }
          catch (_) { return { fail: 'PROPERTY_READ_FAILED' }; }
          if (read.fail) return read;
          if (read.skip) continue;
          result[key] = read.value;
        }
        return { value: result };
      }
      return { fail: 'UNSUPPORTED_TYPE' };
    }
    function normalizeRequest(options) {
      var normalized = attempt(function () { return plain(options, 0); });
      if (!normalized || normalized.fail || normalized.skip || !normalized.value || typeof normalized.value !== 'object' || Array.isArray(normalized.value))
        return { fail: normalized && normalized.fail ? normalized.fail : 'REQUEST_NOT_NORMALIZABLE' };
      return { request: { kind: 'sdk', function: config.functionLabel, parameters: normalized.value } };
    }
    function requestIdentityText(request) {
      var rendered = canonicalText(request, 0);
      return rendered === null ? null : sha256Hex(rendered);
    }
    // Manifest-declared identity normalizations (replay_bundle.py contract): volatile
    // fields (client timestamps, tracking payloads) are rewritten before hashing so the
    // same declaration that pinned them at freeze time matches them at replay time.
    function applyRules(request) {
      var rules = Array.isArray(config.normalizations) ? config.normalizations : [];
      if (!rules.length) return request;
      var clone = attempt(function () { return JSON.parse(JSON.stringify(request)); });
      if (clone === undefined) return request;
      for (var i = 0; i < rules.length; i++) {
        var rule = rules[i];
        if (!rule || typeof rule !== 'object' || (rule.op !== 'set' && rule.op !== 'strip' && rule.op !== 'pin') || typeof rule.path !== 'string') continue;
        var parts = rule.path.split('.');
        var parent = clone, broken = false;
        for (var j = 0; j < parts.length - 1; j++) {
          if (parent === null || typeof parent !== 'object' || Array.isArray(parent)) { broken = true; break; }
          if (!(parts[j] in parent)) {
            if (rule.op === 'set') parent[parts[j]] = {};
            else { broken = true; break; }
          }
          parent = parent[parts[j]];
        }
        if (broken || parent === null || typeof parent !== 'object' || Array.isArray(parent)) continue;
        if (rule.op === 'set') parent[parts[parts.length - 1]] = rule.value;
        else if (rule.op === 'pin') { if (parts[parts.length - 1] in parent) parent[parts[parts.length - 1]] = rule.value; }
        else delete parent[parts[parts.length - 1]];
      }
      return clone;
    }
    // Async hosts report callback exceptions as receipts; the only synchronous fallback
    // rethrows them because there is no timer boundary to absorb the failure.
    function rethrowActive() { return typeof g.setTimeout !== 'function'; }
    function schedule(fn) {
      if (typeof g.setTimeout === 'function') { g.setTimeout(function () { attempt(fn); }, 0); return; }
      fn();
    }
    function deliverCallback(options, callback, argument, recordId, callbackKind, rethrow) {
      if (typeof callback !== 'function') { emit('replay.note', { requestId: recordId, note: 'CALLBACK_ABSENT', callbackKind: callbackKind }); return; }
      try { callback.call(options, argument); }
      catch (error) {
        emit('replay.callback.throw', { requestId: recordId, callbackKind: callbackKind });
        if (rethrow) throw error;
      }
    }
    function deliver(options, record) {
      var parsed = attempt(function () { return JSON.parse(record.payload); });
      if (parsed === undefined) {
        emit('replay.miss', { requestId: record.requestId, reason: 'PAYLOAD_NOT_PARSEABLE' });
        failClosed(options);
        return;
      }
      deliverCallback(options, record.callbackKind === 'fail' ? options && options.fail : options && options.success, parsed, record.requestId, record.callbackKind, rethrowActive());
      deliverCallback(options, options && options.complete, parsed, record.requestId, 'complete', false);
    }
    function failClosed(options) {
      var run = function () {
        var error = { errMsg: 'replay: no frozen response for this request', replayMiss: true };
        if (options && typeof options.fail === 'function') {
          try { options.fail.call(options, error); }
          catch (error_) {
            emit('replay.callback.throw', { callbackKind: 'fail' });
            if (rethrowActive()) throw error_;
          }
        } else emit('replay.note', { note: 'FAIL_CALLBACK_ABSENT' });
        if (options && typeof options.complete === 'function') {
          try { options.complete.call(options, error); }
          catch (_) { emit('replay.callback.throw', { callbackKind: 'complete' }); }
        }
      };
      schedule(run);
    }
    function verifyRecords() {
      var records = Array.isArray(config.records) ? config.records : [];
      if (!records.length) return 'NO_RECORDS';
      var index = {};
      for (var i = 0; i < records.length; i++) {
        var record = records[i];
        if (!record || typeof record !== 'object' || !/^[0-9a-f]{64}$/.test(record.requestId || '') ||
          !/^[0-9a-f]{64}$/.test(record.sha256 || '') || typeof record.payload !== 'string' ||
          (record.callbackKind !== 'success' && record.callbackKind !== 'fail')) return 'INVALID_RECORD_METADATA';
        if (utf8Binary(record.payload).length !== record.byteLength) return 'PAYLOAD_BYTE_LENGTH_MISMATCH';
        if (sha256Hex(record.payload) !== record.sha256) return 'PAYLOAD_HASH_MISMATCH';
        if (!record.request || record.request.kind !== 'sdk' || typeof record.request.function !== 'string' || record.request.function !== config.functionLabel) return 'REQUEST_LABEL_MISMATCH';
        var identity = requestIdentityText(record.request);
        if (identity === null || identity !== record.requestId) return 'REQUEST_IDENTITY_MISMATCH';
        if (index[record.requestId]) return 'DUPLICATE_RECORD_IDENTITY';
        index[record.requestId] = record;
      }
      state.index = index;
      return null;
    }
    function resolveChannel(channelPath) {
      var parts = String(channelPath || '').split('.');
      if (!parts.length || parts.some(part => !/^[A-Za-z_$][\w$]*$/.test(part))) return null;
      var owner = g;
      for (var i = 0; i < parts.length - 1; i++) {
        if (!owner || (typeof owner !== 'object' && typeof owner !== 'function')) return null;
        owner = owner[parts[i]];
      }
      if (!owner || (typeof owner !== 'object' && typeof owner !== 'function')) return null;
      var name = parts[parts.length - 1];
      var descriptor = Object.getOwnPropertyDescriptor(owner, name);
      if (!descriptor || descriptor.get || descriptor.set || !descriptor.writable || typeof descriptor.value !== 'function') return null;
      return { owner: owner, name: name };
    }
    function handle(options) {
      if (state.disabled) {
        // Fail closed: unverifiable data never falls back to the live network.
        emit('replay.miss', { reason: 'REPLAY_DISABLED:' + (state.disabledReason || 'UNVERIFIED') });
        failClosed(options);
        return undefined;
      }
      var normalized = normalizeRequest(options);
      if (normalized.fail) {
        emit('replay.miss', { reason: 'REQUEST_NOT_NORMALIZABLE:' + normalized.fail });
        failClosed(options);
        return undefined;
      }
      var identity = requestIdentityText(applyRules(normalized.request));
      var record = identity === null ? null : state.index[identity];
      if (!record) {
        emit('replay.miss', { requestId: identity === null ? null : identity, reason: 'NO_FROZEN_RESPONSE' });
        failClosed(options);
        return undefined;
      }
      emit('replay.hit', { requestId: identity, responseSha256: record.sha256, deliveredTo: record.callbackKind });
      schedule(function () { deliver(options, record); });
      return undefined;
    }
    var api = {
      ready: function () {
        if (state.hookOk && !state.disabled) send('[EVAL_READY] ' + JSON.stringify({
          runId: config.runId, stateId: config.stateId, channel: 'page-replay'
        }));
      },
      install: function () {
        if (installed) return;
        installed = true;
        var failure = verifyRecords();
        state.disabled = Boolean(failure);
        state.disabledReason = failure;
        emit('replay.boot', { stateId: config.stateId, sourceStateId: config.sourceStateId, dataKey: config.dataKey,
          records: Array.isArray(config.records) ? config.records.length : 0, verified: !state.disabled,
          channel: config.channel, functionLabel: config.functionLabel,
          coverageGaps: ['Only the configured SDK channel is intercepted; requests issued before the hook lands use the live network.',
            'The original request return value (task object) is not provided; abort() callers are unsupported.',
            'HTTP-kind records and assets in the bundle are not served by this probe.',
            'Delivery is asynchronous like network callbacks; exact host scheduling is not reproduced.'] });
        if (state.disabled) emit('replay.disabled', { reason: failure });
        // The hook is installed even when disabled so no request can silently use the live network.
        var attempts = 0;
        (function attemptHook() {
          attempts++;
          var target = resolveChannel(config.channel);
          if (target) {
            target.owner[target.name] = function (options) { return handle(options); };
            state.hookOk = true;
            emit('replay.hook', { ok: true, channel: config.channel, attempts: attempts });
            return;
          }
          if (attempts >= 10) { emit('replay.hook', { ok: false, channel: config.channel, attempts: attempts }); return; }
          if (typeof g.setTimeout === 'function') g.setTimeout(attemptHook, 100);
          else emit('replay.hook', { ok: false, channel: config.channel, attempts: attempts });
        })();
      }
    };
    g.__x2xReplay = api;
    attempt(function () { send('[REPLAY_BOOT] ' + JSON.stringify({ version: 1, runId: config.runId })); });
  } catch (_) { /* bootstrap must stay inert when the host cannot support replay */ }
})
