-- PoE2 First-Principles Research Workbench
-- Long-lived NDJSON JSON-RPC worker running on top of unmodified PathOfBuilding-PoE2 HeadlessWrapper.lua
-- Usage (inside /pob2/src):
--   luajit /bridge/rpc_worker.lua

package.path = "../runtime/lua/?.lua;../runtime/lua/?/init.lua;" .. package.path

-- Keep stdout exclusively for NDJSON JSON-RPC responses; redirect all PoB2 print() noise to stderr.
local protoOut = io.stdout
local rawPrint = print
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

local function stripColorCodes(s)
	if not s then return "" end
	return tostring(s):gsub("%^x%x%x%x%x%x%x", ""):gsub("%^%d", ""):gsub("^%s+", ""):gsub("%s+$", "")
end

-- Build lookup tables for PoB2 Configuration Tab introspection & validation
local configMetaByVar = {}
do
	local curSection = "General"
	for _, vd in ipairs(configOptionsList or {}) do
		if vd.section then
			curSection = stripColorCodes(vd.section)
		elseif vd.var then
			configMetaByVar[vd.var] = {
				var = vd.var,
				section = curSection,
				type = vd.type,
				label = stripColorCodes(vd.label or vd.var),
				list = vd.list,
				defaultIndex = vd.defaultIndex,
				defaultState = vd.defaultState,
			}
		end
	end
end

-- ---------------------------------------------------------------------------
-- Helpers: JSON sanitation, lookups, recalculation, compact scorecard
-- ---------------------------------------------------------------------------

local function sanitize(v, depth)
	depth = depth or 0
	if depth > 6 then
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

local function num(v)
	if type(v) ~= "number" or v ~= v or v == math.huge or v == -math.huge then
		return 0
	end
	return tonumber(string.format("%.4f", v))
end

local function recalculate()
	build.buildFlag = true
	runCallback("OnFrame")
end

-- Build name -> raw unique text index once on startup (instant unique equipping)
local uniquesByLowerName = {}
for slot, list in pairs(data.uniques) do
	if type(list) == "table" then
		for _, rawText in ipairs(list) do
			if type(rawText) == "string" then
				local firstLine = rawText:match("^([^\r\n]+)")
				if firstLine then
					uniquesByLowerName[firstLine:lower()] = { raw = rawText, slot = slot }
				end
			end
		end
	end
end

local function resolveClassIds(className, ascendancyName)
	local tree = build.spec and build.spec.tree
	if not tree or not tree.classes then
		return nil, nil
	end
	local targetClass = className and tostring(className):lower() or nil
	local targetAsc = ascendancyName and tostring(ascendancyName):lower() or nil
	local foundClassId, foundAscId = nil, nil

	for cid, cls in pairs(tree.classes) do
		if type(cls) == "table" then
			local cname = tostring(cls.name or ""):lower()
			if targetClass and cname == targetClass then
				foundClassId = cid
			end
			if targetAsc and type(cls.classes) == "table" then
				for aid, asc in pairs(cls.classes) do
					if type(asc) == "table" and tostring(asc.name or ""):lower() == targetAsc then
						foundClassId = foundClassId or cid
						foundAscId = aid
					end
				end
			end
		end
	end
	return foundClassId, foundAscId
end

local function resolveNodeId(ref)
	if type(ref) == "number" then
		return build.spec.nodes[ref] and ref or nil
	end
	local s = tostring(ref or "")
	local digits = s:match("^node:(%d+)$") or s:match("^(%d+)$")
	if digits then
		local nid = tonumber(digits)
		return build.spec.nodes[nid] and nid or nil
	end
	local low = s:lower()
	for nid, node in pairs(build.spec.nodes) do
		if type(nid) == "number" and type(node) == "table" and node.dn and node.dn:lower() == low then
			return nid
		end
	end
	return nil
end

local function countUnparsedBuildLines()
	local red = {}
	if build.itemsTab and build.itemsTab.slots then
		for slotName, slot in pairs(build.itemsTab.slots) do
			local item = slot.selItemId and slot.selItemId > 0 and build.itemsTab.items[slot.selItemId]
			if item then
				for _, sec in ipairs({ item.implicitModLines, item.explicitModLines, item.enchantModLines }) do
					if type(sec) == "table" then
						for _, ml in ipairs(sec) do
							if ml.line and (ml.extra or not ml.modList or #ml.modList == 0) then
								red[#red + 1] = { source = slotName .. ":" .. (item.title or item.name or ""), line = ml.line }
							end
						end
					end
				end
			end
		end
	end
	if build.spec and build.spec.allocNodes then
		for _, node in pairs(build.spec.allocNodes) do
			if node and (node.unknown or node.extra) and node.sd then
				for i, line in ipairs(node.sd) do
					local nm = node.mods and node.mods[i]
					if nm and (not nm.list or nm.extra) then
						red[#red + 1] = { source = "Passive:" .. (node.dn or tostring(node.id)), line = line }
					end
				end
			end
		end
	end
	return red
end

local function extractScorecard()
	local out = (build.calcsTab and build.calcsTab.mainOutput) or {}
	local redLines = countUnparsedBuildLines()
	local mainGroup = build.skillsTab and build.skillsTab.socketGroupList[build.mainSocketGroup or 1]
	local mainSkillName = ""
	if mainGroup and mainGroup.displaySkillList and mainGroup.displaySkillList[mainGroup.mainActiveSkill or 1] then
		local active = mainGroup.displaySkillList[mainGroup.mainActiveSkill or 1]
		mainSkillName = (active.activeEffect and active.activeEffect.grantedEffect and active.activeEffect.grantedEffect.name) or ""
	end

	local activeGroupCount = 0
	local activeButtonsCount = 0
	local passiveSpiritGroups = 0
	if build.skillsTab and build.skillsTab.socketGroupList then
		for _, sg in ipairs(build.skillsTab.socketGroupList) do
			if sg.enabled ~= false and sg.gemList and #sg.gemList > 0 then
				activeGroupCount = activeGroupCount + 1
				local isPassiveSpirit = false
				local firstActive = sg.displaySkillList and sg.displaySkillList[sg.mainActiveSkill or 1]
				local ge = firstActive and firstActive.activeEffect and firstActive.activeEffect.grantedEffect
				if ge and ge.skillTypes then
					if ge.skillTypes[SkillType.Persistent] or ge.skillTypes[SkillType.Aura] or ge.skillTypes[SkillType.Buff] then
						-- Distinguish passive Spirit buffs/heralds/meta triggers from active mobility skills like Blink
						local gname = tostring(ge.name or ""):lower()
						if not gname:find("blink") and not gname:find("leap") and not gname:find("dash") then
							isPassiveSpirit = true
						end
					end
				end
				if isPassiveSpirit then
					passiveSpiritGroups = passiveSpiritGroups + 1
				else
					activeButtonsCount = activeButtonsCount + 1
				end
			end
		end
	end

	local allocCount = 0
	local ascendAllocCount = 0
	if build.spec and build.spec.allocNodes then
		for _, nd in pairs(build.spec.allocNodes) do
			if nd and nd.type ~= "ClassStart" and nd.type ~= "AscendClassStart" then
				if nd.ascendancyName and nd.ascendancyName ~= "" then
					ascendAllocCount = ascendAllocCount + 1
				else
					allocCount = allocCount + 1
				end
			end
		end
	end
	local lvl = build.characterLevel or 1
	local maxPassivePoints = math.min(123, math.max(0, (lvl - 1) + 24))

	-- Compact Configuration Tab summary (boss preset, non-default combat flags, quest rewards)
	local cfgInput = (build.configTab and build.configTab.input) or {}
	local cfgSet = build.configTab and build.configTab.configSets and build.configTab.configSets[build.configTab.activeConfigSetId]
	local activeOpts = {}
	local activeOptCount = 0
	for var, val in pairs(cfgInput) do
		if type(var) == "string" and not var:match("^quest") and var ~= "customMods" and var ~= "enemyIsBoss" and var ~= "enemyLevel" and var ~= "resistancePenalty" then
			local def = build.configTab and build.configTab.defaultState and build.configTab.defaultState[var]
			if val ~= nil and val ~= false and val ~= "" and val ~= def then
				activeOpts[var] = sanitize(val, 2)
				activeOptCount = activeOptCount + 1
			end
		end
	end
	local qTotal, qSet = 0, 0
	local qUnset = {}
	for _, quest in ipairs(data.questRewards or {}) do
		if quest.useConfig ~= false then
			qTotal = qTotal + 1
			local qk = "quest" .. quest.Description .. quest.Area .. quest.Info
			local qv = cfgInput[qk]
			if qv and qv ~= false and qv ~= "Nothing" and qv ~= "" then
				qSet = qSet + 1
			else
				qUnset[#qUnset + 1] = quest.Description .. ": " .. quest.Area .. " (" .. quest.Info .. ")"
			end
		end
	end
	local customLines = 0
	if cfgSet and cfgSet.customModsList then
		for _, blk in ipairs(cfgSet.customModsList) do
			if blk.enabled ~= false and blk.text and blk.text ~= "" then
				for ln in tostring(blk.text):gmatch("[^\r\n]+") do
					if ln:match("%S") and not ln:match("^%s*#") then
						customLines = customLines + 1
					end
				end
			end
		end
	end

	return {
		character = {
			level = lvl,
			class_name = build.spec and build.spec.curClassName or "",
			ascendancy_name = build.spec and build.spec.curAscendClassName or "",
			allocated_nodes = allocCount,
			max_passive_points = maxPassivePoints,
			unspent_passive_points = math.max(0, maxPassivePoints - allocCount),
			ascendancy_points = ascendAllocCount,
			main_skill = mainSkillName,
			skill_groups = activeGroupCount,
			active_buttons = activeButtonsCount,
			passive_spirit_groups = passiveSpiritGroups,
		},
		config = {
			enemy_is_boss = cfgInput.enemyIsBoss or (build.configTab and build.configTab.defaultState and build.configTab.defaultState.enemyIsBoss) or "Pinnacle",
			enemy_level = cfgInput.enemyLevel or (build.configTab and build.configTab.placeholder and build.configTab.placeholder.enemyLevel) or lvl,
			resistance_penalty = cfgInput.resistancePenalty or -60,
			active_options = activeOpts,
			active_options_count = activeOptCount,
			quest_rewards_configured = qSet,
			quest_rewards_total = qTotal,
			quest_rewards_unset = qUnset,
			custom_mods_lines = customLines,
		},
		offence = {
			combined_dps = num(out.CombinedDPS),
			full_dps = num(out.FullDPS),
			hit_dps = num(out.TotalDPS),
			dot_dps = num(out.TotalDot),
			average_hit = num(out.AverageDamage),
			speed = num(out.Speed),
			crit_chance = num(out.CritChance),
			crit_multiplier = num(out.CritMultiplier),
			hit_chance = num(out.HitChance),
			bleed_dps = num(out.BleedDPS),
			ignite_dps = num(out.IgniteDPS),
			poison_dps = num(out.PoisonDPS),
		},
		defence = {
			life = num(out.Life),
			life_unreserved = num(out.LifeUnreserved),
			life_regen = num(out.LifeRegenRecovery or out.LifeRegen),
			energy_shield = num(out.EnergyShield),
			es_regen = num(out.EnergyShieldRegenRecovery or out.EnergyShieldRegen),
			armour = num(out.Armour),
			phys_dr = num(out.PhysicalDamageReduction),
			evasion = num(out.Evasion),
			evade_chance = num(out.EvadeChance),
			deflection_rating = num(out.DeflectionRating),
			deflect_chance = num(out.DeflectChance),
			block_chance = num(out.BlockChance),
			spell_block_chance = num(out.SpellBlockChance),
			ward = num(out.Ward),
			total_ehp = num(out.TotalEHP),
			phys_max_hit = num(out.PhysicalMaximumHitTaken),
			fire_max_hit = num(out.FireMaximumHitTaken),
			cold_max_hit = num(out.ColdMaximumHitTaken),
			lightning_max_hit = num(out.LightningMaximumHitTaken),
			chaos_max_hit = num(out.ChaosMaximumHitTaken),
			fire_res = num(out.FireResist),
			cold_res = num(out.ColdResist),
			lightning_res = num(out.LightningResist),
			chaos_res = num(out.ChaosResist),
		},
		resources = {
			mana = num(out.Mana),
			mana_unreserved = num(out.ManaUnreserved),
			mana_regen = num(out.ManaRegenRecovery or out.ManaRegen),
			mana_on_kill = num(out.ManaOnKill),
			mana_cost = num(out.ManaCost),
			spirit = num(out.Spirit),
			spirit_unreserved = num(out.SpiritUnreserved),
			move_speed_mod = num(out.EffectiveMovementSpeedMod),
			str = num(out.Str),
			dex = num(out.Dex),
			int = num(out.Int),
			req_str = num(out.ReqStr),
			req_dex = num(out.ReqDex),
			req_int = num(out.ReqInt),
		},
		unparsed_mod_count = #redLines,
		unparsed_mods_sample = (function()
			local s = {}
			for i = 1, math.min(#redLines, 8) do
				s[i] = redLines[i]
			end
			return s
		end)(),
	}
end

-- ---------------------------------------------------------------------------
-- Atomic Patch Operations
-- ---------------------------------------------------------------------------

local function makeGemInstance(spec)
	if type(spec) == "string" then
		return {
			nameSpec = spec,
			level = 20,
			quality = 0,
			enabled = true,
			enableGlobal1 = true,
			enableGlobal2 = true,
		}
	end
	return {
		nameSpec = tostring(spec.name or spec.nameSpec or ""),
		gemId = spec.gem_id or spec.gemId,
		skillId = spec.skill_id or spec.skillId,
		level = tonumber(spec.level) or 20,
		quality = tonumber(spec.quality) or 0,
		enabled = spec.enabled ~= false,
		enableGlobal1 = spec.enableGlobal1 ~= false,
		enableGlobal2 = spec.enableGlobal2 ~= false,
	}
end

local function buildRawItemText(op)
	if op.raw_text then
		return tostring(op.raw_text), op.rarity
	end
	if op.unique_name then
		local u = uniquesByLowerName[tostring(op.unique_name):lower()]
		if not u then
			error("Unique not found in PoB2 data.uniques: " .. tostring(op.unique_name))
		end
		return u.raw, "UNIQUE"
	end
	if op.base_name then
		local rarity = tostring(op.rarity or "RARE"):upper()
		local lines = {
			"Rarity: " .. rarity,
			tostring(op.item_name or ("Workbench " .. tostring(op.base_name))),
			tostring(op.base_name),
		}
		if op.implicits and #op.implicits > 0 then
			lines[#lines + 1] = "Implicits: " .. tostring(#op.implicits)
			for _, imp in ipairs(op.implicits) do
				lines[#lines + 1] = tostring(imp)
			end
		else
			lines[#lines + 1] = "Implicits: 0"
		end
		for _, m in ipairs(op.mods or {}) do
			lines[#lines + 1] = tostring(m)
		end
		return table.concat(lines, "\n"), rarity
	end
	error("equip_item requires raw_text, unique_name, or base_name")
end

local function applyPatchOps(ops)
	if type(ops) ~= "table" then
		return
	end
	local configChanged = false
	local treeChanged = false
	local itemsChanged = false

	for _, op in ipairs(ops) do
		local kind = op.op or op.type

		if kind == "set_character" then
			if op.level then
				build.characterLevelAutoMode = false
				build.characterLevel = tonumber(op.level)
			end
			if op.class_name or op.ascendancy_name then
				local cid, aid = resolveClassIds(op.class_name, op.ascendancy_name)
				if cid then
					build.spec:SelectClass(cid)
					treeChanged = true
				end
				if aid then
					build.spec:SelectAscendClass(aid)
					treeChanged = true
				end
			end

		elseif kind == "reset_tree" then
			build.spec:ResetNodes()
			treeChanged = true

		elseif kind == "allocate_nodes" then
			for _, ref in ipairs(op.nodes or {}) do
				local nid = resolveNodeId(ref)
				if nid then
					local node = build.spec.nodes[nid]
					node.alloc = true
					build.spec.allocNodes[nid] = node
					treeChanged = true
				end
			end

		elseif kind == "deallocate_nodes" then
			for _, ref in ipairs(op.nodes or {}) do
				local nid = resolveNodeId(ref)
				if nid and build.spec.allocNodes[nid] then
					local node = build.spec.nodes[nid]
					node.alloc = false
					build.spec.allocNodes[nid] = nil
					treeChanged = true
				end
			end

		elseif kind == "set_main_skill" or kind == "add_skill_group" then
			local gemList = {}
			if op.active_skill then
				gemList[#gemList + 1] = makeGemInstance(op.active_skill)
			end
			for _, sg in ipairs(op.supports or {}) do
				gemList[#gemList + 1] = makeGemInstance(sg)
			end
			for _, g in ipairs(op.gems or {}) do
				gemList[#gemList + 1] = makeGemInstance(g)
			end

			local group = {
				label = tostring(op.label or ""),
				enabled = op.enabled ~= false,
				includeInFullDPS = op.include_in_full_dps ~= false,
				mainActiveSkill = tonumber(op.main_active_skill) or 1,
				mainActiveSkillCalcs = tonumber(op.main_active_skill) or 1,
				gemList = gemList,
			}
			if op.count then
				gemList[1].count = tonumber(op.count)
			end
			build.skillsTab:ProcessSocketGroup(group)
			if kind == "set_main_skill" then
				local idx = tonumber(op.group_index) or 1
				build.skillsTab.socketGroupList[idx] = group
				build.mainSocketGroup = idx
				build.calcsTab.input.skill_number = idx
			else
				table.insert(build.skillsTab.socketGroupList, group)
				if op.make_main then
					local idx = #build.skillsTab.socketGroupList
					build.mainSocketGroup = idx
					build.calcsTab.input.skill_number = idx
				end
			end

		elseif kind == "clear_skills" then
			build.skillsTab.socketGroupList = {}

		elseif kind == "equip_item" then
			local raw, rarity = buildRawItemText(op)
			local item = new("Item"):Item(raw, rarity, true)
			build.itemsTab:AddItem(item, true)
			local slotName = op.slot or item:GetPrimarySlot()
			if slotName and build.itemsTab.slots[slotName] then
				build.itemsTab.slots[slotName]:SetSelItemId(item.id)
			else
				-- Fallback: pick first compatible slot
				for _, slot in ipairs(build.itemsTab.orderedSlots) do
					if not slot.nodeId and build.itemsTab:IsItemValidForSlot(item, slot.slotName) then
						slot:SetSelItemId(item.id)
						break
					end
				end
			end
			itemsChanged = true

		elseif kind == "unequip_slot" then
			local slotName = op.slot
			if slotName and build.itemsTab.slots[slotName] then
				build.itemsTab.slots[slotName]:SetSelItemId(0)
				itemsChanged = true
			end

		elseif kind == "set_quest_rewards" then
			-- Set PoE2 permanent Act 1-4 + Interlude quest rewards (fixed checkboxes + choice dropdowns)
			local cfgSet = build.configTab.configSets[build.configTab.activeConfigSetId]
			local choices = op.choices or {}
			local preset = op.preset
			for _, quest in ipairs(data.questRewards or {}) do
				if quest.useConfig ~= false then
					local key = "quest" .. quest.Description .. quest.Area .. quest.Info
					if quest.Stat then
						local val = op.enable_all_fixed ~= false
						build.configTab.input[key] = val
						if cfgSet and cfgSet.input then cfgSet.input[key] = val end
					elseif quest.Options then
						local chosen = nil
						-- 1. Match explicit key / info / area substring from op.choices
						for ck, cv in pairs(choices) do
							local ckl = tostring(ck):lower()
							if key:lower() == ckl or tostring(quest.Info):lower():find(ckl, 1, true) or tostring(quest.Area):lower():find(ckl, 1, true) then
								local cvl = tostring(cv):lower()
								for _, opt in ipairs(quest.Options) do
									if opt:lower() == cvl or opt:lower():find(cvl, 1, true) then
										chosen = opt
										break
									end
								end
							end
						end
						-- 2. Balanced endgame preset fallback so no choice quest is left on red "Nothing"
						if not chosen and preset == "endgame_balanced" then
							local prefs = { "resistance", "mana regeneration", "stun", "life", "charm", "spirit", "attribute", "strength", "dexterity", "intelligence" }
							for _, pref in ipairs(prefs) do
								for _, opt in ipairs(quest.Options) do
									if opt:lower():find(pref, 1, true) then
										chosen = opt
										break
									end
								end
								if chosen then break end
							end
							chosen = chosen or quest.Options[1]
						end
						if chosen then
							build.configTab.input[key] = chosen
							if cfgSet and cfgSet.input then cfgSet.input[key] = chosen end
						end
					end
				end
			end
			configChanged = true

		elseif kind == "set_config" then
			local cfgSet = build.configTab.configSets[build.configTab.activeConfigSetId]
			local function applyConfigKeyVal(rawKey, rawVal)
				local varName = tostring(rawKey)
				local meta = configMetaByVar[varName]
				if not meta then
					-- Allow case-insensitive var or label lookup
					local low = varName:lower()
					for vk, m in pairs(configMetaByVar) do
						if vk:lower() == low or m.label:lower() == low then
							varName = vk
							meta = m
							break
						end
					end
				end
				local val = rawVal
				if meta and meta.type == "list" and type(meta.list) == "table" and val ~= nil then
					local lowV = tostring(val):lower()
					for _, opt in ipairs(meta.list) do
						if tostring(opt.val):lower() == lowV or stripColorCodes(opt.label):lower() == lowV then
							val = opt.val
							break
						end
					end
				elseif meta and (meta.type == "count" or meta.type == "integer" or meta.type == "countAllowZero" or meta.type == "float") and type(val) == "string" then
					local n = tonumber(val)
					if n then val = n end
				end
				build.configTab.input[varName] = val
				if cfgSet and cfgSet.input then
					cfgSet.input[varName] = val
				end
				local ctrl = build.configTab.varControls and build.configTab.varControls[varName]
				if ctrl then
					if meta and meta.type == "check" then
						ctrl.state = val and true or false
					elseif meta and meta.type == "list" and ctrl.SelByValue then
						pcall(function() ctrl:SelByValue(val, "val") end)
					elseif ctrl.SetText then
						pcall(function() ctrl:SetText(val ~= nil and tostring(val) or "") end)
					end
				end
				configChanged = true
			end

			-- Standard PoE2 benchmark presets (matching Configuration Tab dropdowns)
			if op.preset then
				local p = tostring(op.preset):lower()
				if p == "pinnacle_boss" or p == "pinnacle" then
					applyConfigKeyVal("resistancePenalty", -60)
					applyConfigKeyVal("enemyIsBoss", "Pinnacle")
					applyConfigKeyVal("enemyLevel", 82)
				elseif p == "uber_pinnacle" or p == "uber" then
					applyConfigKeyVal("resistancePenalty", -60)
					applyConfigKeyVal("enemyIsBoss", "Uber")
					applyConfigKeyVal("enemyLevel", 82)
				elseif p == "standard_boss" or p == "boss" then
					applyConfigKeyVal("resistancePenalty", -60)
					applyConfigKeyVal("enemyIsBoss", "Boss")
					applyConfigKeyVal("enemyLevel", 82)
				elseif p == "mapping" or p == "clear" or p == "normal" then
					applyConfigKeyVal("resistancePenalty", -60)
					applyConfigKeyVal("enemyIsBoss", "None")
					applyConfigKeyVal("enemyLevel", 82)
				end
			end

			for _, k in ipairs(op.unset or {}) do
				applyConfigKeyVal(k, nil)
			end
			for k, v in pairs(op.values or {}) do
				applyConfigKeyVal(k, v)
			end
			if op.custom_mods ~= nil then
				local txt = tostring(op.custom_mods)
				build.configTab.input.customMods = txt
				if cfgSet then
					cfgSet.customModsList = { { title = "Default", enabled = true, text = txt } }
				end
				configChanged = true
			end
			if op.append_custom_mods ~= nil then
				local extraTxt = tostring(op.append_custom_mods)
				local cur = ""
				if cfgSet and cfgSet.customModsList and #cfgSet.customModsList > 0 then
					local parts = {}
					for _, blk in ipairs(cfgSet.customModsList) do
						if blk.enabled ~= false and blk.text and blk.text ~= "" then
							parts[#parts + 1] = blk.text
						end
					end
					cur = table.concat(parts, "\n")
				else
					cur = tostring(build.configTab.input.customMods or "")
				end
				local merged = (cur ~= "") and (cur .. "\n" .. extraTxt) or extraTxt
				build.configTab.input.customMods = merged
				if cfgSet then
					cfgSet.customModsList = { { title = "Default", enabled = true, text = merged } }
				end
				configChanged = true
			end
		end
	end

	if treeChanged then
		build.spec:BuildAllDependsAndPaths()
	end
	if itemsChanged then
		build.itemsTab:PopulateSlots()
	end
	if configChanged then
		build.configTab:BuildModList()
	end
	recalculate()
end

local function extractBreakdown(statName)
	local env = build.calcsTab and build.calcsTab.calcsEnv
	local bd = env and env.player and env.player.breakdown
	if not bd then
		return { error = "No breakdown available" }
	end
	if statName and bd[statName] then
		return {
			stat = statName,
			output_value = sanitize(build.calcsTab.calcsOutput and build.calcsTab.calcsOutput[statName], 2),
			breakdown = sanitize(bd[statName], 4),
		}
	end
	-- Try case-insensitive match or list available keys
	if statName then
		local low = tostring(statName):lower()
		for k, v in pairs(bd) do
			if tostring(k):lower() == low then
				return {
					stat = tostring(k),
					output_value = sanitize(build.calcsTab.calcsOutput and build.calcsTab.calcsOutput[k], 2),
					breakdown = sanitize(v, 4),
				}
			end
		end
	end
	local keys = {}
	for k in pairs(bd) do
		keys[#keys + 1] = tostring(k)
	end
	table.sort(keys)
	return { error = "Stat breakdown not found: " .. tostring(statName), available_keys = keys }
end

-- ---------------------------------------------------------------------------
-- RPC Handlers
-- ---------------------------------------------------------------------------

local handlers = {}

function handlers.ping(_)
	return {
		ready = true,
		tree_version = tostring(latestTreeVersion),
		uniques_indexed = (function()
			local c = 0
			for _ in pairs(uniquesByLowerName) do c = c + 1 end
			return c
		end)(),
	}
end

function handlers.list_quest_rewards(_)
	local out = {}
	for _, quest in ipairs(data.questRewards or {}) do
		if quest.useConfig ~= false then
			out[#out + 1] = {
				key = "quest" .. quest.Description .. quest.Area .. quest.Info,
				act = quest.Description,
				area = quest.Area,
				info = quest.Info,
				stat = quest.Stat,
				options = quest.Options,
			}
		end
	end
	return { quest_rewards = out }
end

function handlers.get_config(params)
	params = params or {}
	if params.base_xml then
		loadBuildFromXML(tostring(params.base_xml), "Session")
		recalculate()
	end
	local onlyShown = params.only_shown ~= false
	local onlyNonDefault = params.only_non_default == true
	local sectionFilter = nil
	if type(params.sections) == "table" and #params.sections > 0 then
		sectionFilter = {}
		for _, s in ipairs(params.sections) do
			sectionFilter[tostring(s):lower()] = true
		end
	end

	local cfgTab = build.configTab
	local cfgInput = (cfgTab and cfgTab.input) or {}
	local cfgPlaceholder = (cfgTab and cfgTab.placeholder) or {}
	local cfgDefault = (cfgTab and cfgTab.defaultState) or {}
	local cfgControls = (cfgTab and cfgTab.varControls) or {}

	local sectionsOut = {}
	local curSection = "General"
	for _, vd in ipairs(configOptionsList or {}) do
		if vd.section then
			curSection = stripColorCodes(vd.section)
		elseif vd.var then
			local secLow = curSection:lower()
			if not sectionFilter or sectionFilter[secLow] then
				local ctrl = cfgControls[vd.var]
				local isShown = false
				if ctrl and ctrl.IsShown then
					local okS, resS = pcall(function() return ctrl:IsShown() end)
					isShown = okS and (resS and true or false) or false
				end
				local val = cfgInput[vd.var]
				local def = cfgDefault[vd.var]
				local isNonDefault = (val ~= nil and val ~= def and val ~= false and val ~= "")
				if (not onlyShown or isShown or isNonDefault) and (not onlyNonDefault or isNonDefault) then
					if not sectionsOut[curSection] then
						sectionsOut[curSection] = {}
					end
					local entry = {
						var = vd.var,
						label = stripColorCodes(vd.label or vd.var),
						type = vd.type,
						shown = isShown,
						value = sanitize(val, 2),
						default = sanitize(def, 2),
					}
					if cfgPlaceholder[vd.var] ~= nil then
						entry.placeholder = sanitize(cfgPlaceholder[vd.var], 2)
					end
					if vd.type == "list" and type(vd.list) == "table" then
						local opts = {}
						for _, o in ipairs(vd.list) do
							opts[#opts + 1] = { val = o.val, label = stripColorCodes(o.label) }
						end
						entry.options = opts
					end
					sectionsOut[curSection][#sectionsOut[curSection] + 1] = entry
				end
			end
		end
	end

	local cfgSet = cfgTab and cfgTab.configSets and cfgTab.configSets[cfgTab.activeConfigSetId]
	local customMods = {}
	if cfgSet and cfgSet.customModsList then
		for _, blk in ipairs(cfgSet.customModsList) do
			if blk.enabled ~= false and blk.text and blk.text ~= "" then
				customMods[#customMods + 1] = { title = blk.title or "Default", text = blk.text }
			end
		end
	end

	return {
		sections = sectionsOut,
		custom_mods = customMods,
		presets = { "pinnacle_boss", "uber_pinnacle", "standard_boss", "mapping" },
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
		scorecard = extractScorecard(),
		xml = params.return_xml and build:SaveDB("workbench") or nil,
	}
end

function handlers.load_xml(params)
	loadBuildFromXML(tostring(params.xml or ""), tostring(params.name or "WorkbenchBuild"))
	recalculate()
	return { scorecard = extractScorecard() }
end

function handlers.export_xml(params)
	local name = tostring((params and params.name) or "WorkbenchBuild")
	local xml = build:SaveDB(name)
	return { xml = xml, scorecard = extractScorecard() }
end

function handlers.patch_build(params)
	if params.base_xml then
		loadBuildFromXML(tostring(params.base_xml), "Session")
	end
	applyPatchOps(params.ops or {})
	return {
		scorecard = extractScorecard(),
		xml = params.return_xml ~= false and build:SaveDB("Session") or nil,
	}
end

function handlers.inspect_breakdown(params)
	if params.base_xml then
		loadBuildFromXML(tostring(params.base_xml), "Session")
		recalculate()
	end
	return extractBreakdown(params.stat_name)
end

function handlers.probe_mechanic(params)
	-- Sterile first-principles lab probe: base setup -> snapshot XML -> run independent cases
	newBuild()
	applyPatchOps(params.setup_ops or {})
	local baseXml = build:SaveDB("ProbeBase")
	local baseScorecard = extractScorecard()
	local inspectStats = params.inspect_stats or {}

	local baseBreakdowns = {}
	for _, st in ipairs(inspectStats) do
		baseBreakdowns[st] = extractBreakdown(st)
	end

	local caseResults = {}
	for _, c in ipairs(params.cases or {}) do
		loadBuildFromXML(baseXml, "ProbeCase")
		applyPatchOps(c.ops or {})
		local sc = extractScorecard()
		local bds = {}
		for _, st in ipairs(inspectStats) do
			bds[st] = extractBreakdown(st)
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
		recalculate()
	end
	local baseScorecard = extractScorecard()
	local category = tostring(params.category or "support")
	local results = {}

	for _, cand in ipairs(params.candidates or {}) do
		loadBuildFromXML(baseXml, "SweepCand")
		local ok, err = pcall(function()
			if category == "support" then
				local grp = build.skillsTab.socketGroupList[build.mainSocketGroup or 1]
				if not grp then
					error("No main socket group in build")
				end
				table.insert(grp.gemList, makeGemInstance(cand))
				build.skillsTab:ProcessSocketGroup(grp)
				recalculate()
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
			results[#results + 1] = {
				candidate = label,
				ok = true,
				scorecard = extractScorecard(),
			}
		else
			results[#results + 1] = {
				candidate = label,
				ok = false,
				error = tostring(err),
			}
		end
	end

	return {
		baseline = baseScorecard,
		results = results,
	}
end

-- ---------------------------------------------------------------------------
-- NDJSON Main Loop
-- ---------------------------------------------------------------------------
io.stderr:write("[rpc_worker] Ready (tree=" .. tostring(latestTreeVersion) .. ")\n")

while true do
	local line = io.read("*l")
	if not line then
		break
	end
	if line:match("%S") then
		local req, _, decErr = dkjson.decode(line)
		local resp
		if type(req) ~= "table" then
			resp = { id = nil, error = "Invalid JSON: " .. tostring(decErr) }
		else
			local method = req.method
			local fn = handlers[method]
			if not fn then
				resp = { id = req.id, error = "Unknown method: " .. tostring(method) }
			else
				local ok, res = pcall(fn, req.params or {})
				if ok then
					resp = { id = req.id, result = res }
				else
					resp = { id = req.id, error = tostring(res) }
				end
			end
		end
		protoOut:write(dkjson.encode(sanitize(resp, 0)), "\n")
		protoOut:flush()
	end
end
