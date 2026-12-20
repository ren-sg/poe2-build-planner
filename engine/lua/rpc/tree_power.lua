-- Native LuaJIT PoB2 passive tree power & class-resolved node evaluator.
-- Evaluates exact real %ΔDPS, %ΔEHP, %ΔMaxHit, %ΔAoE, %ΔSpeed, %ΔMoveSpeed, ΔManaRegen, ΔLife, ΔES
-- in-memory without XML reload overhead, respecting class-specific node overrides (e.g. Witch vs Sorceress).

local U = require("rpc.utils")
local SC = require("rpc.scorecard")

local M = {}

local function snapshotMetrics()
	local sc = SC.extractScorecard()
	local off = sc.offence or {}
	local def = sc.defence or {}
	local res = sc.resources or {}
	local dps = math.max(tonumber(off.full_dps) or 0, tonumber(off.combined_dps) or 0)
	local eleMh = math.min(
		tonumber(def.fire_max_hit) or 0,
		tonumber(def.cold_max_hit) or 0,
		tonumber(def.lightning_max_hit) or 0
	)
	local eleMinRes = math.min(
		tonumber(def.fire_res) or 0,
		tonumber(def.cold_res) or 0,
		tonumber(def.lightning_res) or 0
	)
	return {
		dps = dps,
		ehp = tonumber(def.total_ehp) or 0,
		phys_mh = tonumber(def.phys_max_hit) or 0,
		ele_mh = eleMh,
		chaos_mh = tonumber(def.chaos_max_hit) or 0,
		life = tonumber(def.life) or 0,
		es = tonumber(def.energy_shield) or 0,
		speed = tonumber(off.speed) or 0,
		crit_chance = tonumber(off.crit_chance) or 0,
		aoe_radius = tonumber(off.aoe_radius) or 0,
		move_speed_mod = tonumber(res.move_speed_mod) or 1.0,
		mana_regen = tonumber(res.mana_regen) or 0,
		mana_cost_per_sec = tonumber(res.mana_cost_per_sec) or 0,
		ele_min_res = eleMinRes,
		chaos_res = tonumber(def.chaos_res) or 0,
		str = tonumber(res.str) or 0,
		dex = tonumber(res.dex) or 0,
		int = tonumber(res.int) or 0,
	}
end

local function pctDiff(newVal, baseVal)
	if baseVal and math.abs(baseVal) > 1e-6 then
		return ((newVal - baseVal) / baseVal) * 100.0
	end
	if newVal and math.abs(newVal) > 1e-6 then
		return newVal > 0 and 100.0 or -100.0
	end
	return 0.0
end

local function round2(v)
	return math.floor((tonumber(v) or 0) * 100 + 0.5) / 100
end

local function nodeInfo(nid)
	local nd = build.spec and build.spec.nodes and build.spec.nodes[nid]
	if not nd then
		return nil
	end
	local mods = {}
	for _, line in ipairs(nd.sd or {}) do
		mods[#mods + 1] = tostring(line)
	end
	return {
		node_id = nid,
		name = tostring(nd.dn or ""),
		node_type = tostring(nd.type or "Normal"),
		is_attribute = nd.isAttribute == true,
		ascendancy_name = nd.ascendancyName and tostring(nd.ascendancyName) or "",
		mods = mods,
	}
end

function M.registerTreePower(handlers, _ctx)
	function handlers.evaluate_tree_power(params)
		params = params or {}
		if params.base_xml then
			loadBuildFromXML(tostring(params.base_xml), "TreePower")
		end
		U.recalculate()

		local base = snapshotMetrics()

		local origAlloc = {}
		for nid, nd in pairs(build.spec.allocNodes or {}) do
			if type(nid) == "number" then
				origAlloc[nid] = nd
			end
		end

		local function restoreBaseline()
			for nid, nd in pairs(build.spec.allocNodes or {}) do
				if type(nid) == "number" and not origAlloc[nid] then
					nd.alloc = false
					build.spec.allocNodes[nid] = nil
				end
			end
			for nid, nd in pairs(origAlloc) do
				nd.alloc = true
				build.spec.allocNodes[nid] = nd
			end
			build.spec:BuildAllDependsAndPaths()
		end

		local allocatedInfo = {}
		if params.include_allocated_info ~= false then
			for nid, nd in pairs(origAlloc) do
				if nd.type ~= "ClassStart" and nd.type ~= "AscendClassStart" and (not nd.ascendancyName or nd.ascendancyName == "") then
					allocatedInfo[#allocatedInfo + 1] = nodeInfo(nid)
				end
			end
			table.sort(allocatedInfo, function(a, b) return a.node_id < b.node_id end)
		end

		local inspectedInfo = {}
		for _, rawId in ipairs(params.inspect_nodes or {}) do
			local nid = tonumber(rawId)
			if nid then
				local info = nodeInfo(nid)
				if info then
					inspectedInfo[#inspectedInfo + 1] = info
				end
			end
		end

		local removeResults = {}
		for _, br in ipairs(params.remove_branches or {}) do
			local ids = br.remove_ids or br.node_ids or {}
			local removed = 0
			for _, rawId in ipairs(ids) do
				local nid = tonumber(rawId)
				local nd = nid and build.spec.nodes[nid]
				if nd and build.spec.allocNodes[nid] then
					nd.alloc = false
					build.spec.allocNodes[nid] = nil
					removed = removed + 1
				end
			end
			if removed > 0 then
				build.spec:BuildAllDependsAndPaths()
				U.recalculate()
				local after = snapshotMetrics()
				local tid = tonumber(br.target_id)
				local tInfo = tid and nodeInfo(tid) or nil
				removeResults[#removeResults + 1] = {
					target_id = tid,
					name = (tInfo and tInfo.name) or tostring(br.label or ""),
					node_type = (tInfo and tInfo.node_type) or "",
					mods = (tInfo and tInfo.mods) or {},
					marginal_points = removed,
					remove_ids = ids,
					dps_contrib_pct = round2(pctDiff(base.dps, after.dps)),
					ehp_contrib_pct = round2(pctDiff(base.ehp, after.ehp)),
					phys_mh_contrib_pct = round2(pctDiff(base.phys_mh, after.phys_mh)),
					ele_mh_contrib_pct = round2(pctDiff(base.ele_mh, after.ele_mh)),
					aoe_contrib_pct = round2(pctDiff(base.aoe_radius, after.aoe_radius)),
					move_speed_contrib_pct = round2(pctDiff(base.move_speed_mod, after.move_speed_mod)),
					speed_contrib_pct = round2(pctDiff(base.speed, after.speed)),
					mana_regen_contrib = round2(base.mana_regen - after.mana_regen),
					life_contrib = round2(base.life - after.life),
					es_contrib = round2(base.es - after.es),
					ele_res_contrib = round2(base.ele_min_res - after.ele_min_res),
					chaos_res_contrib = round2(base.chaos_res - after.chaos_res),
				}
				restoreBaseline()
			end
		end

		local defaultAttr = params.default_attribute and tostring(params.default_attribute) or nil
		local addResults = {}
		for _, cand in ipairs(params.add_branches or {}) do
			local ids = cand.add_ids or cand.path_node_ids or {}
			local added = 0
			for _, rawId in ipairs(ids) do
				local nid = tonumber(rawId)
				local nd = nid and build.spec.nodes[nid]
				if nd and not build.spec.allocNodes[nid] then
					nd.alloc = true
					build.spec.allocNodes[nid] = nd
					if nd.isAttribute and defaultAttr and build.spec.GetAttributeIndexForNodeId and build.spec.SwitchAttributeNode then
						local aIdx = build.spec:GetAttributeIndexForNodeId(nid, defaultAttr)
						if aIdx then
							build.spec:SwitchAttributeNode(nid, aIdx)
						end
					end
					added = added + 1
				end
			end
			if added > 0 then
				if not cand.isolated then
					build.spec:BuildAllDependsAndPaths()
				end
				U.recalculate()
				local after = snapshotMetrics()
				local tid = tonumber(cand.target_id)
				local tInfo = tid and nodeInfo(tid) or nil
				addResults[#addResults + 1] = {
					target_id = tid,
					name = (tInfo and tInfo.name) or tostring(cand.label or ""),
					node_type = (tInfo and tInfo.node_type) or "",
					mods = (tInfo and tInfo.mods) or {},
					travel_points = added,
					path_node_ids = ids,
					dps_gain_pct = round2(pctDiff(after.dps, base.dps)),
					ehp_gain_pct = round2(pctDiff(after.ehp, base.ehp)),
					phys_mh_gain_pct = round2(pctDiff(after.phys_mh, base.phys_mh)),
					ele_mh_gain_pct = round2(pctDiff(after.ele_mh, base.ele_mh)),
					aoe_gain_pct = round2(pctDiff(after.aoe_radius, base.aoe_radius)),
					move_speed_gain_pct = round2(pctDiff(after.move_speed_mod, base.move_speed_mod)),
					speed_gain_pct = round2(pctDiff(after.speed, base.speed)),
					mana_regen_gain = round2(after.mana_regen - base.mana_regen),
					life_gain = round2(after.life - base.life),
					es_gain = round2(after.es - base.es),
					ele_res_gain = round2(after.ele_min_res - base.ele_min_res),
					chaos_res_gain = round2(after.chaos_res - base.chaos_res),
				}
				restoreBaseline()
			end
		end

		U.recalculate()
		return {
			baseline = base,
			allocated_nodes = allocatedInfo,
			inspected_nodes = inspectedInfo,
			remove_results = removeResults,
			add_results = addResults,
		}
	end
end

return M
