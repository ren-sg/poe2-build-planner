-- PoE2 First-Principles Research Workbench
-- Long-lived NDJSON JSON-RPC worker running on top of unmodified PathOfBuilding-PoE2 HeadlessWrapper.lua
-- Usage (inside /pob2/src):
--   luajit /bridge/rpc_worker.lua

package.path = "/bridge/?.lua;/bridge/?/init.lua;../runtime/lua/?.lua;../runtime/lua/?/init.lua;" .. package.path

-- Keep stdout exclusively for NDJSON JSON-RPC responses; redirect all PoB2 print() noise to stderr.
local protoOut = io.stdout
_G.print = function(...)
	local n = select("#", ...)
	local parts = {}
	for i = 1, n do
		parts[i] = tostring(select(i, ...))
	end
	io.stderr:write(table.concat(parts, "\t"), "\n")
end

dofile("HeadlessWrapper.lua")
local dkjson = require("dkjson")
local configOptionsList = require("Modules.ConfigOptions")

local U = require("rpc.utils")
local SC = require("rpc.scorecard")
local PatcherMod = require("rpc.patcher")
local ValidatorsMod = require("rpc.validators")
local TreePowerMod = require("rpc.tree_power")

local ctx = {
	configOptionsList = configOptionsList,
	configMetaByVar = U.buildConfigMeta(configOptionsList),
	uniquesByLowerName = U.buildUniquesIndex(),
	runesByLowerName = U.buildRunesIndex(),
}

local patcher = PatcherMod.createPatcher(ctx)
local applyPatchOps = patcher.applyPatchOps

-- ---------------------------------------------------------------------------
-- RPC Handlers
-- ---------------------------------------------------------------------------

local handlers = {}

function handlers.ping(_)
	local uniqueCount, obtainableCount = 0, 0
	for _, u in pairs(ctx.uniquesByLowerName) do
		uniqueCount = uniqueCount + 1
		if u.is_obtainable then
			obtainableCount = obtainableCount + 1
		end
	end
	return {
		ready = true,
		tree_version = tostring(latestTreeVersion),
		uniques_indexed = uniqueCount,
		uniques_obtainable = obtainableCount,
	}
end

function handlers.new_build(params)
	params = params or {}
	newBuild()
	local ops = {}
	if params.level or params.class_name or params.ascendancy_name then
		ops[#ops + 1] = {
			op = "set_character",
			level = params.level or 80,
			class_name = params.class_name,
			ascendancy_name = params.ascendancy_name,
		}
	end
	if params.ops then
		for _, o in ipairs(params.ops) do
			ops[#ops + 1] = o
		end
	end
	applyPatchOps(ops)
	return {
		scorecard = SC.extractScorecard(),
		xml = params.return_xml and build:SaveDB("workbench") or nil,
	}
end

function handlers.load_xml(params)
	loadBuildFromXML(tostring(params.xml or ""), tostring(params.name or "WorkbenchBuild"))
	U.recalculate()
	return { scorecard = SC.extractScorecard() }
end

function handlers.export_xml(params)
	local name = tostring((params and params.name) or "WorkbenchBuild")
	local xml = build:SaveDB(name)
	return { xml = xml, scorecard = SC.extractScorecard() }
end

function handlers.patch_build(params)
	if params.base_xml then
		loadBuildFromXML(tostring(params.base_xml), "Session")
	end
	applyPatchOps(params.ops or {})
	return {
		scorecard = SC.extractScorecard(),
		xml = params.return_xml ~= false and build:SaveDB("Session") or nil,
	}
end

function handlers.inspect_breakdown(params)
	if params.base_xml then
		loadBuildFromXML(tostring(params.base_xml), "Session")
		U.recalculate()
	end
	return SC.extractBreakdown(params.stat_name)
end

function handlers.probe_mechanic(params)
	newBuild()
	applyPatchOps(params.setup_ops or {})
	local baseXml = build:SaveDB("ProbeBase")
	local baseScorecard = SC.extractScorecard()
	local inspectStats = params.inspect_stats or {}

	local baseBreakdowns = {}
	for _, st in ipairs(inspectStats) do
		baseBreakdowns[st] = SC.extractBreakdown(st)
	end

	local caseResults = {}
	for _, c in ipairs(params.cases or {}) do
		loadBuildFromXML(baseXml, "ProbeCase")
		applyPatchOps(c.ops or {})
		local sc = SC.extractScorecard()
		local bds = {}
		for _, st in ipairs(inspectStats) do
			bds[st] = SC.extractBreakdown(st)
		end
		caseResults[#caseResults + 1] = {
			label = tostring(c.label or ("case_" .. tostring(#caseResults + 1))),
			scorecard = sc,
			breakdowns = #inspectStats > 0 and bds or nil,
		}
	end

	return {
		baseline = {
			scorecard = baseScorecard,
			breakdowns = #inspectStats > 0 and baseBreakdowns or nil,
		},
		cases = caseResults,
	}
end

function handlers.sweep_candidates(params)
	local baseXml = tostring(params.base_xml or "")
	if baseXml == "" then
		baseXml = build:SaveDB("SweepBase")
	else
		loadBuildFromXML(baseXml, "SweepBase")
		U.recalculate()
	end
	local baseScorecard = SC.extractScorecard()
	local category = tostring(params.category or "support")
	local results = {}

	for _, cand in ipairs(params.candidates or {}) do
		loadBuildFromXML(baseXml, "SweepCand")
		local ok, err = pcall(function()
			if category == "support" then
				local grp = build.skillsTab.socketGroupList[build.mainSocketGroup or 1]
				if not grp then error("No main socket group in build") end
				table.insert(grp.gemList, PatcherMod.makeGemInstance(cand))
				build.skillsTab:ProcessSocketGroup(grp)
				U.recalculate()
			elseif category == "unique" then
				local op = type(cand) == "table" and cand or { op = "equip_item", unique_name = tostring(cand) }
				op.op = "equip_item"
				applyPatchOps({ op })
			elseif category == "node" or category == "keystone" or category == "notable" then
				applyPatchOps({ { op = "allocate_nodes", nodes = { cand } } })
			elseif category == "custom_mod" then
				applyPatchOps({ { op = "set_config", append_custom_mods = tostring(cand) } })
			elseif category == "ops" then
				applyPatchOps(cand.ops or cand)
			else
				error("Unsupported sweep category: " .. category)
			end
		end)
		local label = type(cand) == "table" and tostring(cand.label or cand.name or cand.unique_name or "item") or tostring(cand)
		if ok then
			results[#results + 1] = { candidate = label, ok = true, scorecard = SC.extractScorecard() }
		else
			results[#results + 1] = { candidate = label, ok = false, error = tostring(err) }
		end
	end

	return { baseline = baseScorecard, results = results }
end

ValidatorsMod.registerValidators(handlers, ctx)
TreePowerMod.registerTreePower(handlers, ctx)

-- ---------------------------------------------------------------------------
-- NDJSON Main Loop
-- ---------------------------------------------------------------------------
io.stderr:write("[rpc_worker] Ready (tree=" .. tostring(latestTreeVersion) .. ")\n")

while true do
	local line = io.read("*l")
	if not line then break end
	if line:match("%S") then
		local req, _, decErr = dkjson.decode(line)
		local resp
		if type(req) ~= "table" then
			resp = { id = nil, error = "Invalid JSON: " .. tostring(decErr) }
		else
			local fn = handlers[req.method]
			if not fn then
				resp = { id = req.id, error = "Unknown method: " .. tostring(req.method) }
			else
				local ok, res = pcall(fn, req.params or {})
				if ok then
					resp = { id = req.id, result = res }
				else
					resp = { id = req.id, error = tostring(res) }
				end
			end
		end
		protoOut:write(dkjson.encode(U.sanitize(resp, 0)), "\n")
		protoOut:flush()
	end
end
