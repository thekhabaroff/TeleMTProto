-- Project-owned experimental TCP handshake profile.
-- It forwards the server's original SYN-ACK, then emits one minimal ACK
-- carrying a byte at the sequence position consumed by the SYN.
function handshake_probe(ctx, desync)
    local dis = desync.dis
    local tcp = dis and dis.tcp
    if not desync.outgoing or not tcp then return VERDICT_PASS end

    local port = tonumber(desync.arg.port)
    if not port or tcp.th_sport ~= port then return VERDICT_PASS end

    local flags = tcp.th_flags or 0
    if bitand(flags, TH_SYN + TH_ACK) ~= TH_SYN + TH_ACK then return VERDICT_PASS end
    if bitand(flags, TH_FIN + TH_RST) ~= 0 or #(dis.payload or "") ~= 0 then return VERDICT_PASS end

    local track = desync.track
    local state = track and track.lua_state
    if not state or state.handshake_probe_done then return VERDICT_PASS end

    local fwmark = tonumber(desync.arg.fwmark)
    if not fwmark or fwmark == 0 then
        DLOG("handshake_probe: missing fwmark; original packet passed")
        return VERDICT_PASS
    end
    local raw = raw_packet(ctx)
    if type(raw) ~= "string" or #raw == 0 then
        DLOG("handshake_probe: original packet unavailable; packet passed")
        return VERDICT_PASS
    end

    local send_options = { fwmark = fwmark }
    local call_ok, original_sent = pcall(rawsend, raw, send_options)
    if not call_ok or not original_sent then
        DLOG("handshake_probe: could not forward original SYN-ACK; packet passed")
        return VERDICT_PASS
    end

    state.handshake_probe_done = true
    local probe = deepcopy(dis)
    probe.tcp.th_flags = TH_ACK
    probe.tcp.th_urp = 0
    probe.tcp.options = {}
    probe.tcp.th_off = 5
    probe.l4_len = 20
    probe.transport_len = 21
    probe.payload = "\x00"

    local probe_call_ok, probe_sent = pcall(rawsend_dissect, probe, send_options)
    if not probe_call_ok or not probe_sent then
        DLOG("handshake_probe: original forwarded; extra probe packet was not sent")
    else
        DLOG("handshake_probe: original forwarded; one-byte probe sent")
    end

    -- The original SYN-ACK was sent explicitly, so drop the queued copy.
    return VERDICT_DROP
end
