-- PoB2 build inspectors & validators: quest rewards, config tab, skill validation, pattern extraction

local U = require("rpc.utils")
local SC = require("rpc.scorecard")

local M = {}

function M.registerValidators(handlers, ctx)
	local configOptionsList = ctx.configOptionsList
	local uniquesByLowerName = ctx.uniquesByLowerName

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
			U.recalculate()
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
				curSection = U.stripColorCodes(vd.section)
			elseif vd.var then
				if not sectionFilter or sectionFilter[curSection:lower()] then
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
						if not sectionsOut[curSection] then sectionsOut[curSection] = {} end
						local entry = {
							var = vd.var,
							label = U.stripColorCodes(vd.label or vd.var),
							type = vd.type,
							shown = isShown,
							value = U.sanitize(val, 2),
							default = U.sanitize(def, 2),
						}
						if cfgPlaceholder[vd.var] ~= nil then
							entry.placeholder = U.sanitize(cfgPlaceholder[vd.var], 2)
						end
						if vd.type == "list" and type(vd.list) == "table" then
							local opts = {}
							for _, o in ipairs(vd.list) do
								opts[#opts + 1] = { val = o.val, label = U.stripColorCodes(o.label) }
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

	function handlers.validate_skills(params)
		params = params or {}
		if params.base_xml then
			loadBuildFromXML(tostring(params.base_xml), "Session")
		end
		U.recalculate()

		local issues = {}
		local groupsChecked = 0
		local calcsEnv = build.calcsTab and build.calcsTab.calcsEnv
		local disabledByGroup = {}
		if calcsEnv and calcsEnv.player and calcsEnv.player.activeSkillList then
			for _, aSkill in ipairs(calcsEnv.player.activeSkillList) do
				if aSkill.socketGroup and aSkill.skillFlags and aSkill.skillFlags.disable then
					disabledByGroup[aSkill.socketGroup] = aSkill.disableReason or "Disabled by PoB2 calc engine"
				end
			end
		end

		local function getWeaponType(slotName)
			local sl = build.itemsTab and build.itemsTab.slots and build.itemsTab.slots[slotName]
			local it = sl and sl.selItemId and sl.selItemId > 0 and build.itemsTab.items[sl.selItemId]
			if not it then return nil end
			if it.weaponData1 and it.weaponData1.type then return it.weaponData1.type end
			if it.base and it.base.type then return it.base.type end
			return nil
		end
		local w1Type = getWeaponType("Weapon 1")
		local w2Type = getWeaponType("Weapon 2")
		local w1SwapType = getWeaponType("Weapon 1 Swap")
		local w2SwapType = getWeaponType("Weapon 2 Swap")

		for idx, sg in ipairs((build.skillsTab and build.skillsTab.socketGroupList) or {}) do
			if sg.enabled ~= false and sg.gemList and #sg.gemList > 0 then
				groupsChecked = groupsChecked + 1
				local grpLabel = (sg.label and sg.label ~= "") and sg.label or ("Group #" .. tostring(idx))

				for _, gem in ipairs(sg.gemList) do
					if gem.enabled ~= false and not gem.grantedEffect and not gem.gemData then
						issues[#issues + 1] = {
							severity = "error",
							type = "unknown_gem",
							group_index = idx,
							group_label = grpLabel,
							gem = tostring(gem.nameSpec or ""),
							reason = "Gem not resolved in PoB2 Gems database",
						}
					end
				end

				local activeList = sg.displaySkillList or {}
				if #activeList == 0 then
					issues[#issues + 1] = {
						severity = "error",
						type = "no_active_skill",
						group_index = idx,
						group_label = grpLabel,
						reason = "Socket group has gems but no resolved active skill",
					}
				else
					local primaryActive = activeList[sg.mainActiveSkill or 1] or activeList[1]
					local age = primaryActive and primaryActive.activeEffect and primaryActive.activeEffect.grantedEffect
					local activeName = (age and age.name) or grpLabel

					if disabledByGroup[sg] then
						issues[#issues + 1] = {
							severity = "error",
							type = "skill_disabled",
							group_index = idx,
							active_skill = activeName,
							reason = tostring(disabledByGroup[sg]),
						}
					end

					if age and type(age.weaponTypes) == "table" and next(age.weaponTypes) ~= nil then
						local useSet1 = (sg.set1 ~= false)
						local useSet2 = (sg.set2 == true)
						local candidateTypes = {}
						if useSet1 then
							if w1Type then candidateTypes[#candidateTypes + 1] = w1Type end
							if w2Type then candidateTypes[#candidateTypes + 1] = w2Type end
						end
						if useSet2 then
							if w1SwapType then candidateTypes[#candidateTypes + 1] = w1SwapType end
							if w2SwapType then candidateTypes[#candidateTypes + 1] = w2SwapType end
						end
						local matched = false
						for _, wt in ipairs(candidateTypes) do
							if age.weaponTypes[wt] then matched = true; break end
						end
						if not matched and not disabledByGroup[sg] then
							local allowed = {}
							for k, v in pairs(age.weaponTypes) do
								if v then allowed[#allowed + 1] = tostring(k) end
							end
							table.sort(allowed)
							issues[#issues + 1] = {
								severity = "error",
								type = "weapon_mismatch",
								group_index = idx,
								active_skill = activeName,
								equipped_weapons = candidateTypes,
								allowed_weapon_types = allowed,
								reason = "Equipped weapon type does not match active skill weaponTypes",
							}
						end
					end

					for _, gem in ipairs(sg.gemList) do
						local gEff = gem.grantedEffect or (gem.gemData and gem.gemData.grantedEffect)
						if gem.enabled ~= false and gEff and gEff.support then
							local supported = false
							for _, aSkill in ipairs(activeList) do
								local okS, canSupp = pcall(calcLib.canGrantedEffectSupportActiveSkill, gEff, aSkill)
								if okS and canSupp then supported = true; break end
							end
							if not supported then
								issues[#issues + 1] = {
									severity = "error",
									type = "incompatible_support",
									group_index = idx,
									active_skill = activeName,
									support = gEff.name or tostring(gem.nameSpec or ""),
									reason = "Support gem cannot support active skill (tag/SkillType mismatch in PoB2 calcLib)",
								}
							end
						end
					end
				end
			end
		end

		return {
			valid = (#issues == 0),
			groups_checked = groupsChecked,
			issue_count = #issues,
			issues = issues,
			equipped_weapons = {
				weapon_1 = w1Type,
				weapon_2 = w2Type,
				weapon_1_swap = w1SwapType,
				weapon_2_swap = w2SwapType,
			},
		}
	end

	function handlers.extract_build_patterns(params)
		params = params or {}
		if params.base_xml then
			loadBuildFromXML(tostring(params.base_xml), "PatternExtract")
			U.recalculate()
		end
		local sc = SC.extractScorecard()

		local skills = {}
		local kits = { curses = {}, marks = {}, persistent_buffs = {}, meta_triggers = {}, active_combat = {} }
		for idx, sg in ipairs((build.skillsTab and build.skillsTab.socketGroupList) or {}) do
			if sg.enabled ~= false and sg.gemList and #sg.gemList > 0 then
				local actives, supports = {}, {}
				local isCurse, isMark, isPersistent, isMeta = false, false, false, false
				local isAsyncDps, isChannelling = false, false
				for _, g in ipairs(sg.gemList) do
					if g.enabled ~= false then
						local ge = g.grantedEffect or (g.gemData and g.gemData.grantedEffect)
						local gname = (ge and ge.name) or tostring(g.nameSpec or "")
						if ge and ge.support then
							supports[#supports + 1] = gname
						else
							actives[#actives + 1] = gname
							local st = ge and ge.skillTypes
							local low = gname:lower()
							if (st and st[SkillType.Curse]) or low:find("curse") or low:find("frostbite") or low:find("conductivity") or low:find("flammability") or low:find("despair") or low:find("hypothermia") or low:find("vulnerability") then
								isCurse = true
							end
							if (st and st[SkillType.Mark]) or low:find("mark") then isMark = true end
							if st and (st[SkillType.Persistent] or st[SkillType.Aura] or st[SkillType.Buff]) then isPersistent = true end
							if low:find("cast on ") or low:find("cast when ") or low:find("cast while ") or low:find("blasphemy") or low:find("invocation") then
								isMeta = true
								isAsyncDps = true
							end
							if st and (
								(SkillType.Totem and st[SkillType.Totem])
								or (SkillType.Minion and st[SkillType.Minion])
								or (SkillType.Triggered and st[SkillType.Triggered])
								or (SkillType.Persistent and st[SkillType.Persistent])
							) then
								isAsyncDps = true
							end
							if low:find("totem") or low:find("ballista") or low:find("tempest bell") or low:find("lightning rod") or low:find("orb of storms") or low:find("solar orb") or low:find("frost bomb") or low:find("living bomb") or low:find("sigil of power") or low:find("herald of") then
								isAsyncDps = true
							end
							if (st and ((SkillType.Channel and st[SkillType.Channel]) or (SkillType.Channelled and st[SkillType.Channelled]))) or low:find("flameblast") or low:find("incinerate") then
								isChannelling = true
							end
						end
					end
				end
				local primary = actives[1] or sg.label or ("Group#" .. tostring(idx))
				if isCurse then kits.curses[#kits.curses + 1] = primary end
				if isMark then kits.marks[#kits.marks + 1] = primary end
				if isMeta then kits.meta_triggers[#kits.meta_triggers + 1] = primary end
				if isPersistent and not isMeta then kits.persistent_buffs[#kits.persistent_buffs + 1] = primary end
				if not isPersistent and not isMeta then kits.active_combat[#kits.active_combat + 1] = primary end

				skills[#skills + 1] = {
					index = idx,
					active = primary,
					actives = actives,
					supports = supports,
					set1 = sg.set1 ~= false,
					set2 = sg.set2 == true,
					include_in_full_dps = sg.includeInFullDPS == true,
					is_async_dps = isAsyncDps,
					is_channelling = isChannelling,
					count = (sg.gemList[1] and sg.gemList[1].count) or 1,
					skill_part = (sg.gemList[1] and sg.gemList[1].skillPart) or nil,
				}
			end
		end

		local slotOrder = {
			"Weapon 1", "Weapon 2", "Weapon 1 Swap", "Weapon 2 Swap",
			"Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Belt",
			"Flask 1", "Flask 2", "Charm 1", "Charm 2", "Charm 3",
		}
		local items, uniques = {}, {}
		local function summarizeItem(slotLabel, item)
			local runes = {}
			for i = 1, (item.itemSocketCount or 0) do
				if item.runes and item.runes[i] and item.runes[i] ~= "None" then
					runes[#runes + 1] = item.runes[i]
				end
			end
			local runeMods = {}
			for _, ml in ipairs(item.runeModLines or {}) do
				if ml.line then runeMods[#runeMods + 1] = ml.line end
			end
			local anoint, enchants = nil, {}
			for _, ml in ipairs(item.enchantModLines or {}) do
				if ml.line then
					local alloc = ml.line:match("^Allocates%s+(.+)$")
					if alloc then anoint = alloc else enchants[#enchants + 1] = ml.line end
				end
			end
			local explicits, implicits = {}, {}
			for _, ml in ipairs(item.explicitModLines or {}) do
				if ml.line then explicits[#explicits + 1] = ml.line end
			end
			for _, ml in ipairs(item.implicitModLines or {}) do
				if ml.line then implicits[#implicits + 1] = ml.line end
			end
			local rarity = tostring(item.rarity or "NORMAL")
			local title = item.title or item.name or ""
			if rarity == "UNIQUE" or rarity == "RELIC" then
				local uMeta = uniquesByLowerName[title:lower()]
				local obt = true
				if uMeta ~= nil then
					obt = (uMeta.is_obtainable == true)
				end
				uniques[#uniques + 1] = {
					slot = slotLabel,
					name = title,
					is_obtainable = obt,
					league = uMeta and uMeta.league or "",
				}
			end
			return {
				slot = slotLabel,
				rarity = rarity,
				name = title,
				base = item.baseName or "",
				quality = item.quality or 0,
				sockets = item.itemSocketCount or 0,
				runes = runes,
				rune_mods = runeMods,
				anoint = anoint,
				enchants = enchants,
				corrupted = item.corrupted == true,
				implicits = implicits,
				explicit_mod_count = #explicits,
				explicit_mods = explicits,
			}
		end

		for _, slotName in ipairs(slotOrder) do
			local sl = build.itemsTab and build.itemsTab.slots and build.itemsTab.slots[slotName]
			local it = sl and sl.selItemId and sl.selItemId > 0 and build.itemsTab.items[sl.selItemId]
			if it then items[#items + 1] = summarizeItem(slotName, it) end
		end

		local jewels = {}
		for _, sid in ipairs(U.getAllocatedJewelSockets()) do
			local sock = build.itemsTab and build.itemsTab.sockets and build.itemsTab.sockets[sid]
			local jit = sock and sock.selItemId and sock.selItemId > 0 and build.itemsTab.items[sock.selItemId]
			if jit then
				local jsum = summarizeItem("Jewel:" .. tostring(sid), jit)
				jsum.node_id = sid
				jewels[#jewels + 1] = jsum
			end
		end

		local keystones, ascNodes, notables, allocIds = {}, {}, {}, {}
		if build.spec and build.spec.allocNodes then
			for nid, nd in pairs(build.spec.allocNodes) do
				if type(nid) == "number" and type(nd) == "table" and nd.type ~= "ClassStart" and nd.type ~= "AscendClassStart" then
					allocIds[#allocIds + 1] = nid
					if nd.type == "Keystone" then
						keystones[#keystones + 1] = nd.dn
					elseif nd.ascendancyName and nd.ascendancyName ~= "" then
						if nd.type == "Notable" then ascNodes[#ascNodes + 1] = nd.dn end
					elseif nd.type == "Notable" then
						notables[#notables + 1] = nd.dn
					end
				end
			end
		end
		table.sort(keystones)
		table.sort(ascNodes)
		table.sort(notables)
		table.sort(allocIds)

		return {
			character = sc.character,
			scorecard_brief = {
				full_dps = sc.offence.full_dps,
				combined_dps = sc.offence.combined_dps,
				life = sc.defence.life,
				es = sc.defence.energy_shield,
				ehp = sc.defence.total_ehp,
				phys_max_hit = sc.defence.phys_max_hit,
				resists = { sc.defence.fire_res, sc.defence.cold_res, sc.defence.lightning_res, sc.defence.chaos_res },
				spirit = sc.resources.spirit,
				spirit_unreserved = sc.resources.spirit_unreserved,
				move_speed_mod = sc.resources.move_speed_mod,
			},
			config = sc.config,
			skills = skills,
			detected_kits = kits,
			uniques = uniques,
			items = items,
			jewels = jewels,
			jewel_sockets_allocated = #U.getAllocatedJewelSockets(),
			keystones = keystones,
			ascendancy_notables = ascNodes,
			notable_count = #notables,
			notables = notables,
			allocated_node_ids = allocIds,
		}
	end
end

return M
