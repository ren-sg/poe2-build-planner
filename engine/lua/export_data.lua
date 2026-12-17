-- PoE2 First-Principles Research Workbench
-- LuaJIT ETL Exporter running on top of unmodified PathOfBuilding-PoE2 HeadlessWrapper.lua
-- Usage (inside /pob2/src):
--   CI=true luajit /bridge/export_data.lua /data/raw_export

package.path = "/bridge/?.lua;/bridge/?/init.lua;../runtime/lua/?.lua;../runtime/lua/?/init.lua;" .. package.path

local outDir = arg[1] or "/data/raw_export"
os.execute("mkdir -p " .. outDir)

local tStart = os.clock()
io.stderr:write("[export_data] Booting HeadlessWrapper.lua ...\n")
dofile("HeadlessWrapper.lua")

local dkjson = require("dkjson")
local H = require("etl.helpers")
local Exporters = require("etl.exporters")

local tBoot = os.clock()
io.stderr:write(string.format("[export_data] HeadlessWrapper ready in %.2fs (tree=%s)\n", tBoot - tStart, tostring(latestTreeVersion)))

local explicitUnsupported = H.loadExplicitUnsupported()
local auditor = H.makeModAuditor(explicitUnsupported)

local skillTypeNames = {}
if SkillType then
	for name, id in pairs(SkillType) do
		skillTypeNames[id] = name
	end
end

local counts = {
	uniques = 0,
	bases = 0,
	skills = 0,
	affixes = 0,
	tree_nodes = 0,
	tree_edges = 0,
}

Exporters.exportUniques(outDir, auditor, counts)
Exporters.exportBases(outDir, auditor, counts)
Exporters.exportSkills(outDir, auditor, skillTypeNames, counts)
Exporters.exportAffixes(outDir, auditor, counts)
Exporters.exportTree(outDir, auditor, counts)

local tEnd = os.clock()
local manifest = {
	pob2_tree_version = tostring(latestTreeVersion),
	pob2_live_target_version = tostring(liveTargetVersion or ""),
	export_seconds = tonumber(string.format("%.2f", tEnd - tStart)),
	boot_seconds = tonumber(string.format("%.2f", tBoot - tStart)),
	counts = counts,
	explicit_unsupported_rules_loaded = (function()
		local c = 0
		for _ in pairs(explicitUnsupported) do c = c + 1 end
		return c
	end)(),
}

local mf = H.openWriter(outDir, "manifest.json")
mf:write(dkjson.encode(manifest, { indent = true }), "\n")
mf:close()

io.stderr:write(string.format(
	"[export_data] Done in %.2fs | uniques=%d bases=%d skills=%d affixes=%d tree_nodes=%d tree_edges=%d\n",
	tEnd - tStart,
	counts.uniques,
	counts.bases,
	counts.skills,
	counts.affixes,
	counts.tree_nodes,
	counts.tree_edges
))
