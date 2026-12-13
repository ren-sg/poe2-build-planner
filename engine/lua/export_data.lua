-- PoE2 First-Principles Research Workbench
-- LuaJIT ETL Exporter running on top of unmodified PathOfBuilding-PoE2 HeadlessWrapper.lua
-- Usage (inside /pob2/src):
--   CI=true luajit /bridge/export_data.lua /data/raw_export

package.path = "../runtime/lua/?.lua;../runtime/lua/?/init.lua;" .. package.path

local outDir = arg[1] or "/data/raw_export"
os.execute("mkdir -p " .. outDir)

local tStart = os.clock()
io.stderr:write("[export_data] Booting HeadlessWrapper.lua ...\n")
dofile("HeadlessWrapper.lua")

local dkjson = require("dkjson")
local tBoot = os.clock()
io.stderr:write(string.format("[export_data] HeadlessWrapper ready in %.2fs (tree=%s)\n", tBoot - tStart, tostring(latestTreeVersion)))

-- ---------------------------------------------------------------------------
-- Helpers: JSON safety, slugging, range normalization, unsupportedModList
-- ---------------------------------------------------------------------------

local function sanitize(v, depth)
	depth = depth or 0
	if depth > 8 then
		return nil
	end
	local tv = type(v)
	if tv == "nil" or tv == "boolean" or tv == "string" then
		return v
	elseif tv == "number" then
		if v ~= v or v == math.huge or v == -math.huge then
			return nil
		end
		return v
	elseif tv == "table" then
		-- Detect dense 1..N array vs map
		local n = #v
		local count = 0
		for _ in pairs(v) do
			count = count + 1
		end
		if count == 0 then
			return {}
		end
		if n > 0 and n == count then
			local arr = {}
			for i = 1, n do
				local sv = sanitize(v[i], depth + 1)
				if sv ~= nil then
					arr[#arr + 1] = sv
				end
			end
			return arr
		else
			local obj = {}
			for k, val in pairs(v) do
				local tk = type(k)
				if tk == "string" or tk == "number" then
					local sv = sanitize(val, depth + 1)
					if sv ~= nil then
						obj[tostring(k)] = sv
					end
				end
			end
			return obj
		end
	end
	return nil
end

local function jsonLine(tbl)
	return dkjson.encode(sanitize(tbl))
end

local function openWriter(filename)
	local path = outDir .. "/" .. filename
	local f, err = io.open(path, "w")
	if not f then
		error("Failed to open " .. path .. ": " .. tostring(err))
	end
	return f
end

local function slugify(s)
	s = tostring(s or ""):lower()
	s = s:gsub("[^a-z0-9]+", "_")
	s = s:gsub("^_+", ""):gsub("_+$", "")
	return s
end

-- Resolve PoB range syntax like (10-20) or (1.5-2.5) to midpoint for ModParser check
local function resolveRanges(line)
	if type(line) ~= "string" then
		return ""
	end
	-- Strip PoB formatting tags like {variant:1}, {tags:...}, {range:...}, {crafted}, {fractured}
	local clean = line:gsub("{[^}]+}", "")
	clean = clean:gsub("%(([%-%d%.]+)%-([%-%d%.]+)%)", function(a, b)
		local na, nb = tonumber(a), tonumber(b)
		if na and nb then
			local mid = (na + nb) / 2
			if mid == math.floor(mid) then
				return tostring(math.floor(mid))
			end
			return string.format("%.2f", mid)
		end
		return a
	end)
	clean = clean:gsub("^%s+", ""):gsub("%s+$", "")
	return clean
end

-- Load explicit unsupportedModList keys directly from Modules/ModParser.lua (read-only)
local explicitUnsupported = {}
do
	local f = io.open("Modules/ModParser.lua", "r")
	if f then
		local inBlock = false
		for line in f:lines() do
			if not inBlock and line:find("local unsupportedModList%s*=") then
				inBlock = true
			elseif inBlock then
				if line:match("^}") then
					break
				end
				local key = line:match('%["(.-)"%]%s*=%s*true')
				if key then
					explicitUnsupported[key:lower()] = true
				end
			end
		end
		f:close()
	end
end

local function isExplicitUnsupported(line)
	local lower = tostring(line or ""):lower():gsub("^%s+", ""):gsub("%s+$", "")
	if explicitUnsupported[lower] then
		return true
	end
	-- Also check normalized number form
	local norm = lower:gsub("[%+%-]?%d+%.?%d*", "1")
	return explicitUnsupported[norm] == true
end

local function compactModAst(modList)
	if type(modList) ~= "table" then
		return {}
	end
	local out = {}
	for _, m in ipairs(modList) do
		if type(m) == "table" and m.name then
			local tags = {}
			for i = 1, #m do
				local t = m[i]
				if type(t) == "table" then
					tags[#tags + 1] = sanitize(t, 2)
				end
			end
			local val = m.value
			if type(val) == "table" and val.mod then
				val = {
					nested_mod = val.mod.name,
					nested_type = val.mod.type,
					nested_value = sanitize(val.mod.value, 2),
				}
			else
				val = sanitize(val, 2)
			end
			out[#out + 1] = {
				name = tostring(m.name),
				type = tostring(m.type or ""),
				value = val,
				flags = m.flags or 0,
				keyword_flags = m.keywordFlags or 0,
				tags = #tags > 0 and tags or nil,
			}
		end
	end
	return out
end

local function classifyModLine(rawLine, modList, extra)
	local cleaned = resolveRanges(rawLine)
	if cleaned == "" then
		return "SUPPORTED", nil, {}
	end
	local hasExtra = type(extra) == "string" and extra:match("%S") ~= nil
	local hasMods = type(modList) == "table" and #modList > 0
	if hasMods and not hasExtra then
		return "SUPPORTED", nil, compactModAst(modList)
	elseif hasMods and hasExtra then
		return "PARTIAL", extra:gsub("^%s+", ""):gsub("%s+$", ""), compactModAst(modList)
	elseif isExplicitUnsupported(cleaned) then
		return "UNSUPPORTED_EXPLICIT", cleaned, {}
	else
		return "UNSUPPORTED_UNPARSED", hasExtra and extra:gsub("^%s+", ""):gsub("%s+$", "") or cleaned, {}
	end
end

local function parseLineWithModParser(rawLine)
	local cleaned = resolveRanges(rawLine)
	if cleaned == "" then
		return "SUPPORTED", nil, {}
	end
	local ok, modList, extra = pcall(modLib.parseMod, cleaned)
	if not ok then
		return "UNSUPPORTED_UNPARSED", cleaned, {}
	end
	return classifyModLine(rawLine, modList, extra)
end

-- Reverse lookup for SkillType enum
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

-- ---------------------------------------------------------------------------
-- 1. Export Uniques (instantiated via PoB2's own `new("Item", raw)` parser)
-- ---------------------------------------------------------------------------
do
	local f = openWriter("uniques.jsonl")
	local seen = {}
	local slotKeys = {}
	for slot in pairs(data.uniques) do
		slotKeys[#slotKeys + 1] = slot
	end
	table.sort(slotKeys)

	for _, slot in ipairs(slotKeys) do
		local list = data.uniques[slot]
		if type(list) == "table" then
			for idx, rawText in ipairs(list) do
				if type(rawText) == "string" and rawText:match("%S") then
					local ok, item = pcall(function()
						return new("Item"):Item(rawText, "UNIQUE", true)
					end)
					if not ok then
						io.stderr:write("[export_data] WARN Item parse failed (" .. slot .. "#" .. idx .. "): " .. tostring(item) .. "\n")
					end
					local name, baseName, itemType, subType
					local mods = {}
					local tags = {}
					local grantedSkills = {}
					local reqs = {}
					local variants = {}

					if ok and item and (item.title or item.name) then
						name = item.title or item.name
						baseName = item.baseName or ""
						itemType = item.type or slot
						subType = item.base and item.base.subType or nil
						if item.base and item.base.tags then
							for t, v in pairs(item.base.tags) do
								if v then
									tags[#tags + 1] = tostring(t)
								end
							end
							table.sort(tags)
						end
						if item.requirements then
							reqs = sanitize(item.requirements, 2) or {}
						end
						if item.variantList then
							variants = sanitize(item.variantList, 2) or {}
						end
						if item.grantedSkills then
							for _, gs in ipairs(item.grantedSkills) do
								grantedSkills[#grantedSkills + 1] = {
									skill_id = gs.skillId,
									level = gs.level,
									triggered = gs.triggered,
								}
							end
						end

						local sections = {
							{ "enchant", item.enchantModLines },
							{ "implicit", item.implicitModLines },
							{ "explicit", item.explicitModLines },
						}
						for _, sec in ipairs(sections) do
							local secName, lines = sec[1], sec[2]
							if type(lines) == "table" then
								for _, ml in ipairs(lines) do
									if type(ml) == "table" and ml.line and ml.line:match("%S") then
										local status, extraStr, ast
										if ml.modList or ml.extra then
											status, extraStr, ast = classifyModLine(ml.line, ml.modList, ml.extra)
										else
											status, extraStr, ast = parseLineWithModParser(ml.line)
										end
										mods[#mods + 1] = {
											section = secName,
											text = ml.line,
											support_status = status,
											unparsed_extra = extraStr,
											parsed_mods = ast,
										}
									end
								end
							end
						end
					else
						-- Fallback: extract title/base from raw lines
						local lines = {}
						for l in rawText:gmatch("[^\r\n]+") do
							lines[#lines + 1] = l
						end
						name = lines[1] or ("unique_" .. slot .. "_" .. idx)
						baseName = lines[2] or ""
						itemType = slot
					end

					local uid = "unique:" .. slugify(name)
					if seen[uid] then
						seen[uid] = seen[uid] + 1
						uid = uid .. "_" .. seen[uid]
					else
						seen[uid] = 1
					end

					local rec = {
						id = uid,
						entity_type = "unique",
						name = name,
						slot = slot,
						item_type = itemType,
						sub_type = subType,
						base_name = baseName,
						tags = tags,
						requirements = reqs,
						variants = variants,
						granted_skills = grantedSkills,
						mods = mods,
					}
					f:write(jsonLine(rec), "\n")
					counts.uniques = counts.uniques + 1
				end
			end
		end
	end
	f:close()
end

-- ---------------------------------------------------------------------------
-- 2. Export Base Items
-- ---------------------------------------------------------------------------
do
	local f = openWriter("bases.jsonl")
	local baseKeys = {}
	for k in pairs(data.itemBases) do
		baseKeys[#baseKeys + 1] = k
	end
	table.sort(baseKeys)

	local seen = {}
	for _, baseKey in ipairs(baseKeys) do
		local b = data.itemBases[baseKey]
		if type(b) == "table" then
			local name = b.name or baseKey
			local bid = "base:" .. slugify(baseKey)
			if seen[bid] then
				seen[bid] = seen[bid] + 1
				bid = bid .. "_" .. seen[bid]
			else
				seen[bid] = 1
			end

			local tags = {}
			if type(b.tags) == "table" then
				for t, v in pairs(b.tags) do
					if v then
						tags[#tags + 1] = tostring(t)
					end
				end
				table.sort(tags)
			end

			local mods = {}
			if type(b.implicit) == "string" and b.implicit:match("%S") then
				for line in b.implicit:gmatch("[^\r\n]+") do
					local status, extraStr, ast = parseLineWithModParser(line)
					mods[#mods + 1] = {
						section = "implicit",
						text = line,
						support_status = status,
						unparsed_extra = extraStr,
						parsed_mods = ast,
					}
				end
			end

			local rec = {
				id = bid,
				entity_type = "base_item",
				name = name,
				slot = b.type or "",
				item_type = b.type or "",
				sub_type = b.subType,
				tags = tags,
				requirements = sanitize(b.req, 2) or {},
				weapon = sanitize(b.weapon, 2),
				armour = sanitize(b.armour, 2),
				flask = sanitize(b.flask, 2),
				charm = sanitize(b.charm, 2),
				socket_limit = b.socketLimit,
				implicit_mod_types = sanitize(b.implicitModTypes, 2),
				mods = mods,
			}
			f:write(jsonLine(rec), "\n")
			counts.bases = counts.bases + 1
		end
	end
	f:close()
end

-- ---------------------------------------------------------------------------
-- 3. Export Active Skills, Support Gems, and Granted Skills
-- ---------------------------------------------------------------------------
do
	local f = openWriter("skills.jsonl")
	-- Map grantedEffectId -> gem metadata
	local gemByEffect = {}
	if type(data.gems) == "table" then
		for gemId, gem in pairs(data.gems) do
			if type(gem) == "table" and gem.grantedEffectId then
				gemByEffect[gem.grantedEffectId] = {
					gem_id = gemId,
					name = gem.name,
					game_id = gem.gameId,
					tags = gem.tags,
					tag_string = gem.tagString,
					req_str = gem.reqStr,
					req_dex = gem.reqDex,
					req_int = gem.reqInt,
					natural_max_level = gem.naturalMaxLevel,
				}
			end
		end
	end

	local skillIds = {}
	for sid in pairs(data.skills) do
		skillIds[#skillIds + 1] = sid
	end
	table.sort(skillIds)

	for _, sid in ipairs(skillIds) do
		local sk = data.skills[sid]
		if type(sk) == "table" then
			local gem = gemByEffect[sid]
			local isSupport = sk.support == true
			local entityType
			if isSupport then
				entityType = "support_gem"
			elseif gem then
				entityType = "active_skill"
			else
				entityType = "granted_skill"
			end

			local name = (gem and gem.name) or sk.name or sid
			local tags = {}
			local tagSet = {}
			if gem and type(gem.tags) == "table" then
				for t, v in pairs(gem.tags) do
					if v and not tagSet[t] then
						tagSet[t] = true
						tags[#tags + 1] = tostring(t)
					end
				end
			end
			if type(sk.skillTypes) == "table" then
				for stId, v in pairs(sk.skillTypes) do
					if v then
						local stName = skillTypeNames[stId] or ("SkillType_" .. tostring(stId))
						if not tagSet[stName] then
							tagSet[stName] = true
							tags[#tags + 1] = stName
						end
					end
				end
			end
			table.sort(tags)

			local weaponTypes = {}
			if type(sk.weaponTypes) == "table" then
				for wt, v in pairs(sk.weaponTypes) do
					if v then
						weaponTypes[#weaponTypes + 1] = tostring(wt)
					end
				end
				table.sort(weaponTypes)
			end

			-- Extract compact scaling summary (level 1 & level 20 or max available)
			local levels = sk.levels or {}
			local lvlKeys = {}
			for lk in pairs(levels) do
				if type(lk) == "number" then
					lvlKeys[#lvlKeys + 1] = lk
				end
			end
			table.sort(lvlKeys)
			local lvlMin = lvlKeys[1]
			local lvlSample = levels[20] and 20 or lvlKeys[#lvlKeys]

			local scalingSummary = {}
			if lvlMin and levels[lvlMin] then
				scalingSummary.level_min = { level = lvlMin, data = sanitize(levels[lvlMin], 3) }
			end
			if lvlSample and levels[lvlSample] then
				scalingSummary.level_ref = { level = lvlSample, data = sanitize(levels[lvlSample], 3) }
			end

			-- Audit statSets & generate readable stat descriptions + ModParser/SkillStatMap support status
			local mods = {}
			local statSets = sk.statSets or {}
			for ssIdx, ss in ipairs(statSets) do
				if type(ss) == "table" then
					-- Build stat map at reference level for StatDescriber
					local statsValues = {}
					if type(ss.constantStats) == "table" then
						for _, cs in ipairs(ss.constantStats) do
							if type(cs) == "table" and cs[1] then
								statsValues[cs[1]] = cs[2] or 1
							end
						end
					end
					if type(ss.stats) == "table" then
						local ssLvl = (ss.levels and (ss.levels[lvlSample or 20] or ss.levels[lvlMin or 1])) or {}
						for i, statName in ipairs(ss.stats) do
							if type(statName) == "string" then
								local val = ssLvl[i]
								if val == nil then
									val = 1
								end
								statsValues[statName] = val
							end
						end
					end

					-- Readable lines via StatDescriber (best-effort)
					local describedLines = {}
					if data.describeStats and ss.statDescriptionScope then
						local okDesc, lines = pcall(data.describeStats, statsValues, ss.statDescriptionScope)
						if okDesc and type(lines) == "table" then
							describedLines = lines
						end
					end
					for _, dl in ipairs(describedLines) do
						if type(dl) == "string" and dl:match("%S") then
							mods[#mods + 1] = {
								section = "description",
								text = dl,
								support_status = "SUPPORTED",
								unparsed_extra = nil,
								parsed_mods = {},
							}
						end
					end

					-- Exact SkillStatMap coverage audit for every internal stat key
					local checkedStats = {}
					local function auditStatKey(statKey)
						if type(statKey) ~= "string" or checkedStats[statKey] then
							return
						end
						checkedStats[statKey] = true
						local mapped = (ss.statMap and ss.statMap[statKey]) or (data.skillStatMap and data.skillStatMap[statKey])
						if mapped then
							local ast = compactModAst(mapped)
							mods[#mods + 1] = {
								section = "skill_stat",
								text = statKey,
								support_status = "SUPPORTED",
								unparsed_extra = nil,
								parsed_mods = ast,
							}
						else
							mods[#mods + 1] = {
								section = "skill_stat",
								text = statKey,
								support_status = "UNSUPPORTED_UNPARSED",
								unparsed_extra = statKey,
								parsed_mods = {},
							}
						end
					end

					if type(ss.stats) == "table" then
						for _, statKey in ipairs(ss.stats) do
							auditStatKey(statKey)
						end
					end
					if type(ss.constantStats) == "table" then
						for _, cs in ipairs(ss.constantStats) do
							if type(cs) == "table" then
								auditStatKey(cs[1])
							end
						end
					end
					-- Also capture baseMods defined directly on the statSet
					if type(ss.baseMods) == "table" and #ss.baseMods > 0 then
						mods[#mods + 1] = {
							section = "base_mods",
							text = "statSet[" .. ssIdx .. "].baseMods",
							support_status = "SUPPORTED",
							unparsed_extra = nil,
							parsed_mods = compactModAst(ss.baseMods),
						}
					end
				end
			end

			local rec = {
				id = "skill:" .. sid,
				entity_type = entityType,
				skill_id = sid,
				gem_id = gem and gem.gem_id or nil,
				name = name,
				description = sk.description,
				is_support = isSupport,
				cast_time = sk.castTime,
				color = sk.color,
				tags = tags,
				tag_string = gem and gem.tag_string or nil,
				weapon_types = weaponTypes,
				requirements = gem and {
					str = gem.req_str,
					dex = gem.req_dex,
					int = gem.req_int,
				} or {},
				scaling_summary = scalingSummary,
				mods = mods,
			}
			f:write(jsonLine(rec), "\n")
			counts.skills = counts.skills + 1
		end
	end
	f:close()
end

-- ---------------------------------------------------------------------------
-- 4. Export Item Affixes, Runes, SoulCores, Charms, Jewels, Corrupted, Emotions
-- ---------------------------------------------------------------------------
do
	local f = openWriter("affixes.jsonl")

	local modCategories = {}
	for cat in pairs(data.itemMods) do
		modCategories[#modCategories + 1] = cat
	end
	table.sort(modCategories)

	local seenAffix = {}
	for _, cat in ipairs(modCategories) do
		local tbl = data.itemMods[cat]
		if type(tbl) == "table" then
			local keys = {}
			for k in pairs(tbl) do
				keys[#keys + 1] = k
			end
			table.sort(keys, function(a, b) return tostring(a) < tostring(b) end)

			for _, modId in ipairs(keys) do
				local m = tbl[modId]
				if type(m) == "table" then
					local mods = {}
					for i = 1, #m do
						local line = m[i]
						if type(line) == "string" and line:match("%S") then
							local status, extraStr, ast = parseLineWithModParser(line)
							mods[#mods + 1] = {
								section = "affix",
								text = line,
								support_status = status,
								unparsed_extra = extraStr,
								parsed_mods = ast,
							}
						end
					end

					-- Runes / SoulCores in ModRunes have nested slot maps (e.g., weapon, armour, caster, ...)
					if #mods == 0 then
						for subSlot, subVal in pairs(m) do
							if type(subVal) == "table" then
								for i = 1, #subVal do
									local line = subVal[i]
									if type(line) == "string" and line:match("%S") then
										local status, extraStr, ast = parseLineWithModParser(line)
										mods[#mods + 1] = {
											section = tostring(subSlot),
											text = line,
											support_status = status,
											unparsed_extra = extraStr,
											parsed_mods = ast,
										}
									end
								end
							end
						end
					end

					local tags = {}
					if type(m.modTags) == "table" then
						for _, t in ipairs(m.modTags) do
							tags[#tags + 1] = tostring(t)
						end
					end
					if m.type then
						tags[#tags + 1] = tostring(m.type)
					end
					tags[#tags + 1] = tostring(cat)

					local aid = "affix:" .. slugify(cat) .. ":" .. tostring(modId)
					if seenAffix[aid] then
						seenAffix[aid] = seenAffix[aid] + 1
						aid = aid .. "_" .. seenAffix[aid]
					else
						seenAffix[aid] = 1
					end

					local rec = {
						id = aid,
						entity_type = (cat == "Runes") and "rune_or_soulcore" or "affix",
						name = m.affix or tostring(modId),
						mod_id = tostring(modId),
						category = tostring(cat),
						affix_type = m.type,
						affix_group = m.group,
						level = m.level,
						weight_keys = sanitize(m.weightKey, 2),
						tags = tags,
						mods = mods,
					}
					f:write(jsonLine(rec), "\n")
					counts.affixes = counts.affixes + 1
				end
			end
		end
	end

	-- Also export Liquid Emotions (Anoint recipes / modifiers) if present
	if type(data.emotions) == "table" then
		for emoKey, emo in pairs(data.emotions) do
			if type(emo) == "table" then
				local mods = {}
				if type(emo.mod) == "string" and emo.mod:match("%S") then
					local status, extraStr, ast = parseLineWithModParser(emo.mod)
					mods[#mods + 1] = {
						section = "emotion",
						text = emo.mod,
						support_status = status,
						unparsed_extra = extraStr,
						parsed_mods = ast,
					}
				end
				local rec = {
					id = "emotion:" .. slugify(tostring(emoKey)),
					entity_type = "liquid_emotion",
					name = emo.name or tostring(emoKey),
					category = "LiquidEmotions",
					tags = { "LiquidEmotion", "Anoint" },
					raw = sanitize(emo, 2),
					mods = mods,
				}
				f:write(jsonLine(rec), "\n")
				counts.affixes = counts.affixes + 1
			end
		end
	end

	f:close()
end

-- ---------------------------------------------------------------------------
-- 5. Export Passive Skill Tree (latestTreeVersion) + Graph Edges
-- ---------------------------------------------------------------------------
do
	local tree = main and main.tree and main.tree[latestTreeVersion]
	if not tree then
		error("Passive tree not loaded for version: " .. tostring(latestTreeVersion))
	end

	local fn = openWriter("tree_nodes.jsonl")
	local fe = openWriter("tree_edges.jsonl")
	local seenEdges = {}

	local nodeIds = {}
	for nid in pairs(tree.nodes) do
		if type(nid) == "number" then
			nodeIds[#nodeIds + 1] = nid
		end
	end
	table.sort(nodeIds)

	for _, nid in ipairs(nodeIds) do
		local node = tree.nodes[nid]
		if type(node) == "table" then
			local ntype = "small"
			if node.type == "Keystone" then
				ntype = "keystone"
			elseif node.type == "Notable" then
				ntype = "notable"
			elseif node.type == "Socket" then
				ntype = "jewel_socket"
			elseif node.type == "Mastery" then
				ntype = "mastery"
			elseif node.type == "ClassStart" then
				ntype = "class_start"
			elseif node.type == "AscendClassStart" then
				ntype = "ascendancy_start"
			elseif node.ascendancyName and node.ascendancyName ~= "" then
				ntype = "ascendancy"
			end

			local entityType = "passive_small"
			if ntype == "keystone" then
				entityType = "keystone"
			elseif node.ascendancyName and node.ascendancyName ~= "" then
				entityType = "ascendancy_node"
			elseif ntype == "notable" then
				entityType = "notable"
			elseif ntype == "jewel_socket" then
				entityType = "jewel_socket"
			end

			local mods = {}
			if type(node.sd) == "table" then
				for i, line in ipairs(node.sd) do
					if type(line) == "string" and line:match("%S") then
						local parsedEntry = node.mods and node.mods[i]
						if parsedEntry and parsedEntry.combined then
							-- Combined with preceding line; mark supported without duplicating AST
							mods[#mods + 1] = {
								section = "passive",
								text = line,
								support_status = "SUPPORTED",
								unparsed_extra = nil,
								parsed_mods = {},
							}
						elseif parsedEntry then
							local status, extraStr, ast = classifyModLine(line, parsedEntry.list, parsedEntry.extra)
							mods[#mods + 1] = {
								section = "passive",
								text = line,
								support_status = status,
								unparsed_extra = extraStr,
								parsed_mods = ast,
							}
						else
							local status, extraStr, ast = parseLineWithModParser(line)
							mods[#mods + 1] = {
								section = "passive",
								text = line,
								support_status = status,
								unparsed_extra = extraStr,
								parsed_mods = ast,
							}
						end
					end
				end
			end

			local tags = { ntype }
			if node.ascendancyName and node.ascendancyName ~= "" then
				tags[#tags + 1] = node.ascendancyName
			end
			if node.recipe and #node.recipe > 0 then
				tags[#tags + 1] = "anointable"
			end

			local linked = {}
			if type(node.linkedId) == "table" then
				for _, targetId in ipairs(node.linkedId) do
					if type(targetId) == "number" then
						linked[#linked + 1] = targetId
						local a, b = nid, targetId
						if a > b then a, b = b, a end
						local ek = a .. ":" .. b
						if not seenEdges[ek] then
							seenEdges[ek] = true
							fe:write(jsonLine({ src = a, dst = b }), "\n")
							counts.tree_edges = counts.tree_edges + 1
						end
					end
				end
			end

			local rec = {
				id = "node:" .. tostring(nid),
				node_id = nid,
				entity_type = entityType,
				node_type = ntype,
				name = node.dn or ("Node " .. tostring(nid)),
				ascendancy_name = node.ascendancyName,
				class_start_index = node.classStartIndex,
				x = node.x,
				y = node.y,
				group_id = node.g,
				orbit = node.o,
				orbit_index = node.oidx,
				recipe = sanitize(node.recipe, 2),
				is_multiple_choice = node.isMultipleChoice or false,
				is_multiple_choice_option = node.isMultipleChoiceOption or false,
				unknown_flag = node.unknown or false,
				extra_flag = node.extra or false,
				tags = tags,
				linked_ids = linked,
				mods = mods,
			}
			fn:write(jsonLine(rec), "\n")
			counts.tree_nodes = counts.tree_nodes + 1
		end
	end
	fn:close()
	fe:close()
end

-- ---------------------------------------------------------------------------
-- 6. Write Manifest
-- ---------------------------------------------------------------------------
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

local mf = openWriter("manifest.json")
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
