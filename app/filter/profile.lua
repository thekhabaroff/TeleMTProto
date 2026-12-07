local SEQ_SPACE = 4294967296
local DEF_HOLD = 500
local DEF_TOTAL = 55296
local DEF_SEG = 1300
local DEF_TSBACK = 120000
local DEF_SEQOFF = 0x40000000
local DEF_HOLDWIN = 500
local DEF_SH = 92
local DEF_SHLIMIT = 8192
local DEF_BANNER = "SSH-2.0-OpenSSH_9.6p1 Ubuntu-3ubuntu13.5\r\n"
local TAIL_CAP = 8192
local bridge_pending = {}
local bridge_count, bridge_sweep_at = 0, 0

-- string.unpack в песочнице nfqws2 недоступен — считаем байты вручную.
local function u32be(d, pos)
	return d:byte(pos) * 16777216 + d:byte(pos + 1) * 65536 + d:byte(pos + 2) * 256 + d:byte(pos + 3)
end

local function u32bin(v)
	v = v % SEQ_SPACE
	return string.char(math.floor(v / 16777216) % 256,
		math.floor(v / 65536) % 256, math.floor(v / 256) % 256, v % 256)
end

local function is_ios_syn(tcp)
	if tcp.th_win ~= 65535 or not tcp.options then return false end
	local o, n = tcp.options, #tcp.options
	if n == 8 and o[8].kind == 0 then n = 7 end
	return n == 7 and o[1].kind == 2 and o[2].kind == 1 and o[3].kind == 3 and
		o[4].kind == 1 and o[5].kind == 1 and o[6].kind == 8 and o[7].kind == 4
end

local function bridge_state(dis, state, outgoing, flags)
	local tcp = dis.tcp
	local syn = bitand(flags, TH_SYN + TH_ACK)
	if syn ~= TH_SYN and syn ~= TH_SYN + TH_ACK then return state.bridge_flow end
	local now = os.time()
	if now >= bridge_sweep_at then
		for key, entry in pairs(bridge_pending) do
			if entry.expires <= now then
				bridge_pending[key], bridge_count = nil, bridge_count - 1
			end
		end
		bridge_sweep_at = now + 5
	end
	if not outgoing and syn == TH_SYN then
		if state.bridge_flow then return state.bridge_flow end
		local key = dis.ip.ip_src .. ":" .. tcp.th_sport .. ":" .. ((tcp.th_seq + 1) % SEQ_SPACE)
		local entry = bridge_pending[key]
		if entry then
			entry.flow = nil
			return nil
		end
		if bridge_count < 4096 then
			local flow = {}
			bridge_pending[key] = { flow = flow, expires = now + 30 }
			bridge_count = bridge_count + 1
			state.bridge_flow = flow
			return flow
		end
		return nil
	end
	if outgoing and syn == TH_SYN + TH_ACK then
		local key = dis.ip.ip_dst .. ":" .. tcp.th_dport .. ":" .. tcp.th_ack
		local entry = bridge_pending[key]
		local flow = entry and entry.expires > now and entry.flow
		if flow and (not state.bridge_flow or state.bridge_flow == flow) then
			bridge_pending[key], bridge_count = nil, bridge_count - 1
			state.bridge_flow = flow
		end
		return state.bridge_flow
	end
end

local function ts_shift(dis, delta)
	local tcp = dis.tcp
	if not tcp or not tcp.options then return false end
	local i = find_tcp_option(tcp.options, TCP_KIND_TS)
	if not i then return false end
	local d = tcp.options[i].data
	if not d or #d < 8 then return false end
	local tsval = u32be(d, 1)
	local tsecr = d:sub(5, 8)
	tcp.options[i].data = u32bin(tsval - delta) .. tsecr
	return true
end

local function piece(banner, off, len)
	local s = off == 0 and banner or ""
	if #s >= len then return s:sub(1, len) end
	local fill = "0123456789abcdef"
	local need = len - #s
	local reps = math.ceil(need / #fill)
	return s .. string.rep(fill, reps):sub(1, need)
end

local function fake_desync(desync, dis)
	return {
		dis = dis,
		arg = {},
		ifout = nil,
		fwmark = desync.fwmark,
		tcp_mss = desync.tcp_mss or 1400,
		outgoing = false,
		track = desync.track,
	}
end

local function send_fakes(desync, opt)
	local dis = deepcopy(desync.dis)
	local ok
	if opt.mode == "badseq" then
		dis.tcp.th_seq = (dis.tcp.th_seq + opt.seqoff) % SEQ_SPACE
		ok = true
	else
		ok = ts_shift(dis, opt.tsback)
	end
	if not ok then return 0 end
	dis.payload = ""
	local fake = {
		dis = dis,
		arg = {},
		ifout = desync.ifout,
		fwmark = desync.fwmark,
		tcp_mss = desync.tcp_mss or 1400,
		outgoing = true,
		track = desync.track,
	}
	local sent = 0
	for off = 0, opt.total - 1, opt.seg do
		local len = math.min(opt.seg, opt.total - off)
		if not rawsend_payload_segmented(fake, piece(opt.banner, off, len), off) then break end
		sent = sent + len
	end
	DLOG("paws: sent "..sent.." mode="..opt.mode.." ok="..tostring(ok).." seqoff="..opt.seqoff)
	return sent
end

local function flush_tail(desync, state)
	local list = state.paws_pending
	if not list then return 0 end
	local total = 0
	for i = 1, #list do
		local p = list[i]
		if rawsend_payload_segmented(fake_desync(desync, p.dis), p.dis.payload) then
			total = total + #p.dis.payload
		end
	end
	state.paws_pending = nil
	return total
end

local function stash(state, dis, payload, seq_off)
	if not state.paws_pending then state.paws_pending = {} end
	local used = state.paws_bytes or 0
	if used + #payload > TAIL_CAP then return false end
	local d = deepcopy(dis)
	d.payload = payload
	d.tcp.th_seq = (d.tcp.th_seq + seq_off) % SEQ_SPACE
	table.insert(state.paws_pending, { dis = d })
	state.paws_bytes = used + #payload
	return true
end

function paws(ctx, desync)
	local dis = desync.dis
	local tcp = dis.tcp
	local state = desync.track and desync.track.lua_state
	if not tcp or not state then return VERDICT_PASS end
	local flags = tcp.th_flags
	if bitand(flags, TH_FIN + TH_RST) ~= 0 then return VERDICT_PASS end
	-- DNAT меняет адрес/порт между forward и postrouting.
	if desync.arg.bridge and dis.ip then
		state = bridge_state(dis, state, desync.outgoing, flags)
		if not state then return VERDICT_PASS end
	end
	local payload = dis.payload or ""
	local hold = tonumber(desync.arg.hold) or DEF_HOLD
	local mode = desync.arg.mode or "ts"
	local ios_mode = desync.arg.ios or "all"

	if desync.outgoing then
		if bitand(flags, TH_SYN + TH_ACK) == TH_SYN + TH_ACK then
			if state.paws_ios then
				state.paws_sisn = tcp.th_seq
				state.paws_ok = true
				state.paws_ready = true
				DLOG("paws: ios chop only")
				return VERDICT_PASS
			end
			state.paws_client0 = tcp.th_ack
			state.paws_sisn = tcp.th_seq
			local has_ts = find_tcp_option(tcp.options, TCP_KIND_TS) ~= nil
			-- Клиентам без TCP-timestamps отправляем внеоконный вариант.
			local effmode = mode
			if mode ~= "chop" and mode ~= "badseq" and not has_ts then effmode = "badseq" end
			state.paws_effmode = effmode
			state.paws_ok = (effmode == "badseq") or (mode == "chop") or has_ts
			DLOG("paws: synack mode="..mode.." eff="..effmode.." ts="..tostring(has_ts))
			if mode == "chop" then state.paws_ready = true; return VERDICT_PASS end
			local hw = tonumber(desync.arg.holdwin) or DEF_HOLDWIN
			if state.paws_ok and hw > 0 then
				tcp.th_win = hw
				state.paws_holdwin = hw
				DLOG("paws: synack win "..hw)
				return VERDICT_MODIFY
			end
			return VERDICT_PASS
		end
		if state.paws_ok and not state.paws_ready and #payload == 0
				and bitand(flags, TH_ACK) ~= 0 then
			local acked = (tcp.th_ack - (state.paws_client0 or 0)) % SEQ_SPACE
			if state.paws_client0 and acked >= hold then
				send_fakes(desync, {
					mode = state.paws_effmode or mode,
					total = tonumber(desync.arg.total) or DEF_TOTAL,
					seg = tonumber(desync.arg.seg) or DEF_SEG,
					tsback = tonumber(desync.arg.tsback) or DEF_TSBACK,
					seqoff = tonumber(desync.arg.seqoff) or DEF_SEQOFF,
					banner = desync.arg.banner or DEF_BANNER,
				})
				state.paws_ready = true
				local sent = flush_tail(desync, state)
				DLOG("paws: tail flushed "..sent)
			end
			return VERDICT_PASS
		end
		if state.paws_ok and state.paws_ready and #payload > 0 and state.paws_sisn then
			local sh = tonumber(desync.arg.sh) or DEF_SH
			local lim = tonumber(desync.arg.shlimit) or DEF_SHLIMIT
			local offset = (tcp.th_seq - (state.paws_sisn + 1)) % SEQ_SPACE
			if sh > 0 and offset < lim then
				for off = 0, #payload - 1, sh do
					if not rawsend_payload_segmented(desync, payload:sub(off + 1, off + sh), off) then
						return VERDICT_PASS
					end
				end
				DLOG("paws: sh chopped "..#payload.." by "..sh.." at "..offset)
				return VERDICT_DROP
			end
		end
		return VERDICT_PASS
	end

	if ios_mode ~= "all" and #payload == 0 and bitand(flags, TH_SYN + TH_ACK) == TH_SYN and is_ios_syn(tcp) then
		state.paws_ios = true
		DLOG("paws: ios client")
		return VERDICT_PASS
	end

	-- Входящие данные клиента.
	if #payload == 0 or not state.paws_client0 or not state.paws_ok then return VERDICT_PASS end
	if state.paws_ready then return VERDICT_PASS end
	local offset = (tcp.th_seq - state.paws_client0) % SEQ_SPACE
	if not state.paws_hold then
		if offset ~= 0 or #payload <= hold then return VERDICT_PASS end
		local head = payload:sub(1, hold)
		if not rawsend_payload_segmented(desync, head) then return VERDICT_PASS end
		if not stash(state, dis, payload:sub(hold + 1), hold) then return VERDICT_PASS end
		state.paws_hold = true
		DLOG("paws: hold "..hold.." of "..#payload)
		return VERDICT_DROP
	end
	if stash(state, dis, payload, 0) then return VERDICT_DROP end
	state.paws_ready = true
	flush_tail(desync, state)
	return VERDICT_PASS
end
