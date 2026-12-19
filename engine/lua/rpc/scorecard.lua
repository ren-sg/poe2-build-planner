-- Compact PoB2 build scorecard & CalcBreakdown extractor

local U = require("rpc.utils")

local M = {}

function M.extractScorecard()
	local out = (build.calcsTab and build.calcsTab.mainOutput) or {}
	local redLines = U.countUnparsedBuildLines()
	local mainGroup = build.skillsTab and build.skillsTab.socketGroupList[build.mainSocketGroup or 1]
	local mainSkillName = ""
	if mainGroup and mainGroup.displaySkillList and mainGroup.displaySkillList[mainGroup.mainActiveSkill or 1] then
		local active = mainGroup.displaySkillList[mainGroup.mainActiveSkill or 1]
		mainSkillName = (active.activeEffect and active.activeEffect.grantedEffect and active.activeEffect.grantedEffect.name) or ""
	end

	local activeGroupCount = 0
	local activeButtonsCount = 0
	local passiveSpiritGroups = 0
	local usesWeaponSwap = false
	local hasSwapWeapon = false
	if build.itemsTab and build.itemsTab.slots then
		for _, swSlot in ipairs({ "Weapon 1 Swap", "Weapon 2 Swap" }) do
			local s = build.itemsTab.slots[swSlot]
			if s and s.selItemId and s.selItemId > 0 then
				hasSwapWeapon = true
				break
			end
		end
	end
	if build.skillsTab and build.skillsTab.socketGroupList then
		for _, sg in ipairs(build.skillsTab.socketGroupList) do
			if sg.enabled ~= false and sg.gemList and #sg.gemList > 0 then
				activeGroupCount = activeGroupCount + 1
				if sg.set2 == true and (sg.set1 == false or hasSwapWeapon) then
					usesWeaponSwap = true
				end
				local isPassiveSpirit = false
				local firstActive = sg.displaySkillList and sg.displaySkillList[sg.mainActiveSkill or 1]
				local ge = firstActive and firstActive.activeEffect and firstActive.activeEffect.grantedEffect
				if ge and ge.skillTypes then
					if ge.skillTypes[SkillType.Persistent] or ge.skillTypes[SkillType.Aura] or ge.skillTypes[SkillType.Buff] or ge.skillTypes[SkillType.Triggered] then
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

	local cfgInput = (build.configTab and build.configTab.input) or {}
	local cfgSet = build.configTab and build.configTab.configSets and build.configTab.configSets[build.configTab.activeConfigSetId]
	local activeOpts = {}
	local activeOptCount = 0
	for var, val in pairs(cfgInput) do
		if type(var) == "string" and not var:match("^quest") and var ~= "customMods" and var ~= "enemyIsBoss" and var ~= "enemyLevel" and var ~= "resistancePenalty" then
			local def = build.configTab and build.configTab.defaultState and build.configTab.defaultState[var]
			if val ~= nil and val ~= false and val ~= "" and val ~= def then
				activeOpts[var] = U.sanitize(val, 2)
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
			uses_weapon_swap = usesWeaponSwap,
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
			combined_dps = U.num(out.CombinedDPS),
			full_dps = U.num(out.FullDPS),
			hit_dps = U.num(out.TotalDPS),
			dot_dps = U.num(out.TotalDot),
			average_hit = U.num(out.AverageDamage),
			speed = U.num(out.Speed),
			crit_chance = U.num(out.CritChance),
			crit_multiplier = U.num(out.CritMultiplier),
			hit_chance = U.num(out.HitChance),
			aoe_radius = U.num(out.AreaOfEffectRadiusMetres),
			bleed_dps = U.num(out.BleedDPS),
			ignite_dps = U.num(out.IgniteDPS),
			poison_dps = U.num(out.PoisonDPS),
		},
		defence = {
			life = U.num(out.Life),
			life_unreserved = U.num(out.LifeUnreserved),
			life_regen = U.num(out.NetLifeRegen ~= nil and out.NetLifeRegen or (out.LifeRegenRecovery or out.LifeRegen)),
			life_regen_gross = U.num(out.LifeRegenRecovery or out.LifeRegen),
			life_degen = U.num(out.TotalBuildDegen),
			life_leech_rate = U.num(out.LifeLeechGainRate),
			energy_shield = U.num(out.EnergyShield),
			es_regen = U.num(out.EnergyShieldRegenRecovery or out.EnergyShieldRegen),
			es_leech_rate = U.num(out.EnergyShieldLeechGainRate),
			es_recharge = U.num(out.EnergyShieldRecharge),
			armour = U.num(out.Armour),
			phys_dr = U.num(out.PhysicalDamageReduction),
			evasion = U.num(out.Evasion),
			evade_chance = U.num(out.EvadeChance),
			deflection_rating = U.num(out.DeflectionRating),
			deflect_chance = U.num(out.DeflectChance),
			block_chance = U.num(out.EffectiveBlockChance or out.BlockChance),
			spell_block_chance = U.num(out.EffectiveSpellBlockChance or out.SpellBlockChance),
			ward = U.num(out.Ward),
			total_ehp = U.num(out.TotalEHP),
			phys_max_hit = U.num(out.PhysicalMaximumHitTaken),
			fire_max_hit = U.num(out.FireMaximumHitTaken),
			cold_max_hit = U.num(out.ColdMaximumHitTaken),
			lightning_max_hit = U.num(out.LightningMaximumHitTaken),
			chaos_max_hit = U.num(out.ChaosMaximumHitTaken),
			fire_res = U.num(out.FireResist),
			cold_res = U.num(out.ColdResist),
			lightning_res = U.num(out.LightningResist),
			chaos_res = U.num(out.ChaosResist),
		},
		resources = {
			mana = U.num(out.Mana),
			mana_unreserved = U.num(out.ManaUnreserved),
			mana_regen = U.num(out.NetManaRegen ~= nil and out.NetManaRegen or (out.ManaRegenRecovery or out.ManaRegen)),
			mana_regen_gross = U.num(out.ManaRegenRecovery or out.ManaRegen),
			mana_leech_rate = U.num(out.ManaLeechGainRate),
			mana_on_kill = U.num(out.ManaOnKill),
			mana_cost = U.num(out.ManaCost),
			mana_cost_per_sec = U.num(out.ManaPerSecondCost),
			mana_net_sustain = U.num(
				(out.NetManaRegen ~= nil and out.NetManaRegen or (out.ManaRegenRecovery or out.ManaRegen) or 0)
					+ (out.ManaLeechGainRate or 0)
					- (out.ManaPerSecondCost or 0)
			),
			life_cost = U.num(out.LifeCost),
			life_cost_per_sec = U.num(out.LifePerSecondCost),
			spirit = U.num(out.Spirit),
			spirit_unreserved = U.num(out.SpiritUnreserved),
			move_speed_mod = U.num(out.EffectiveMovementSpeedMod),
			str = U.num(out.Str),
			dex = U.num(out.Dex),
			int = U.num(out.Int),
			req_str = U.num(out.ReqStr),
			req_dex = U.num(out.ReqDex),
			req_int = U.num(out.ReqInt),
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

function M.extractBreakdown(statName)
	local env = build.calcsTab and build.calcsTab.calcsEnv
	local bd = env and env.player and env.player.breakdown
	if not bd then
		return { error = "No breakdown available" }
	end
	if statName and bd[statName] then
		return {
			stat = statName,
			output_value = U.sanitize(build.calcsTab.calcsOutput and build.calcsTab.calcsOutput[statName], 2),
			breakdown = U.sanitize(bd[statName], 4),
		}
	end
	if statName then
		local low = tostring(statName):lower()
		for k, v in pairs(bd) do
			if tostring(k):lower() == low then
				return {
					stat = tostring(k),
					output_value = U.sanitize(build.calcsTab.calcsOutput and build.calcsTab.calcsOutput[k], 2),
					breakdown = U.sanitize(v, 4),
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

return M
