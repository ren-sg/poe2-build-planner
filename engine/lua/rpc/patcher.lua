-- Atomic PoB2 build patch engine (tree, skills, items, runes, jewels, config, quest rewards)

local U = require("rpc.utils")

local M = {}

function M.makeGemInstance(spec)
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

function M.createPatcher(ctx)
	local uniquesByLowerName = ctx.uniquesByLowerName
	local runesByLowerName = ctx.runesByLowerName
	local configMetaByVar = ctx.configMetaByVar

	local function buildRawItemText(op)
		if op.raw_text then
			return tostring(op.raw_text), op.rarity
		end
		if op.unique_name then
			local u = uniquesByLowerName[tostring(op.unique_name):lower()]
			if not u then
				error("Unique not found in PoB2 data.uniques: " .. tostring(op.unique_name))
			end
			if not u.is_obtainable and op.allow_legacy ~= true then
				error("Unique is marked 'No longer obtainable' (legacy): " .. tostring(op.unique_name))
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
		error("equip_item/equip_jewel requires raw_text, unique_name, or base_name")
	end

	local function ensureCurrentVariant(item, op)
		if op.variant ~= nil then
			item.variant = tonumber(op.variant)
			return true
		end
		if type(item.variantList) == "table" and #item.variantList > 0 then
			for i, vn in ipairs(item.variantList) do
				if tostring(vn):lower():gsub("^%s+", ""):gsub("%s+$", "") == "current" then
					if item.variant ~= i then
						item.variant = i
						return true
					end
					break
				end
			end
		end
		return false
	end

	local function applyItemEnhancements(item, op)
		local dirty = ensureCurrentVariant(item, op)
		if op.quality ~= nil then
			item.quality = tonumber(op.quality)
			dirty = true
		end
		if op.corrupted ~= nil then
			item.corrupted = op.corrupted and true or false
			dirty = true
		end
		if op.anoint and tostring(op.anoint) ~= "" then
			local txt = tostring(op.anoint)
			if not txt:match("^Allocates ") then
				txt = "Allocates " .. txt
			end
			item.enchantModLines = item.enchantModLines or {}
			table.insert(item.enchantModLines, { line = txt, enchant = true })
			dirty = true
		end
		if type(op.enchants) == "table" and #op.enchants > 0 then
			item.enchantModLines = item.enchantModLines or {}
			for _, enc in ipairs(op.enchants) do
				table.insert(item.enchantModLines, { line = tostring(enc), enchant = true })
			end
			dirty = true
		end
		local extraRawRuneLines = {}
		if op.sockets ~= nil or (type(op.runes) == "table" and #op.runes > 0) then
			local reqSockets = math.max(tonumber(op.sockets) or 0, type(op.runes) == "table" and #op.runes or 0)
			if reqSockets > 0 then
				item.itemSocketCount = reqSockets
				item.runes = item.runes or {}
				for i = 1, reqSockets do
					local r = type(op.runes) == "table" and op.runes[i] or nil
					if r and tostring(r) ~= "" then
						local canon = runesByLowerName[tostring(r):lower()]
						if canon then
							item.runes[i] = canon
						else
							item.runes[i] = "None"
							extraRawRuneLines[#extraRawRuneLines + 1] = tostring(r)
						end
					else
						item.runes[i] = item.runes[i] or "None"
					end
				end
				if item.UpdateRunes then
					item:UpdateRunes()
				end
				for _, rawRune in ipairs(extraRawRuneLines) do
					item.runeModLines = item.runeModLines or {}
					table.insert(item.runeModLines, { line = rawRune, rune = true, enchant = true })
				end
				dirty = true
			end
		end
		if dirty then
			item:BuildAndParseRaw()
			if #extraRawRuneLines > 0 and (#(item.runeModLines or {}) == 0) then
				for _, rawRune in ipairs(extraRawRuneLines) do
					local modList, extra = modLib.parseMod(rawRune)
					table.insert(item.runeModLines, { line = rawRune, modList = modList or {}, extra = extra, rune = true, enchant = true })
				end
				item:BuildAndParseRaw()
			end
		end
		return item
	end

	local function pruneReplacedItem(prevItemId, newItemId)
		if not prevItemId or prevItemId <= 0 or prevItemId == newItemId then
			return
		end
		local stillUsed = false
		for _, sl in pairs(build.itemsTab.slots or {}) do
			if sl.selItemId == prevItemId then
				stillUsed = true
				break
			end
		end
		if not stillUsed and build.itemsTab.itemSets then
			for _, iset in pairs(build.itemsTab.itemSets) do
				for _, slRef in pairs(iset or {}) do
					if type(slRef) == "table" and slRef.selItemId == prevItemId then
						stillUsed = true
						break
					end
				end
				if stillUsed then break end
			end
		end
		if not stillUsed then
			build.itemsTab.items[prevItemId] = nil
			if build.itemsTab.itemOrderList then
				for idx = #build.itemsTab.itemOrderList, 1, -1 do
					if build.itemsTab.itemOrderList[idx] == prevItemId then
						table.remove(build.itemsTab.itemOrderList, idx)
					end
				end
			end
		end
	end

	local function applyConfigKeyVal(cfgSet, rawKey, rawVal)
		local varName = tostring(rawKey)
		local meta = configMetaByVar[varName]
		if not meta then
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
				if tostring(opt.val):lower() == lowV or U.stripColorCodes(opt.label):lower() == lowV then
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
	end

	local function applyPatchOps(ops)
		if type(ops) ~= "table" then
			return
		end
		local configChanged, treeChanged, itemsChanged = false, false, false

		for _, op in ipairs(ops) do
			local kind = op.op or op.type

			if kind == "set_character" then
				if op.level then
					build.characterLevelAutoMode = false
					build.characterLevel = tonumber(op.level)
				end
				if op.class_name or op.ascendancy_name then
					local cid, aid = U.resolveClassIds(op.class_name, op.ascendancy_name)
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
				local attrCycle = type(op.attribute_cycle) == "table" and op.attribute_cycle or nil
				local attrOverrides = type(op.attribute_overrides) == "table" and op.attribute_overrides or nil
				local cycleIdx = 0
				for _, ref in ipairs(op.nodes or {}) do
					local nid = U.resolveNodeId(ref)
					if nid then
						local node = build.spec.nodes[nid]
						node.alloc = true
						build.spec.allocNodes[nid] = node
						treeChanged = true
						if node.isAttribute and build.spec.GetAttributeIndexForNodeId and build.spec.SwitchAttributeNode then
							local chosenAttr = nil
							if attrOverrides then
								chosenAttr = attrOverrides[tostring(nid)] or attrOverrides[nid]
							end
							if not chosenAttr and attrCycle and #attrCycle > 0 then
								cycleIdx = cycleIdx + 1
								chosenAttr = attrCycle[((cycleIdx - 1) % #attrCycle) + 1]
							end
							if chosenAttr then
								local attrIdx = build.spec:GetAttributeIndexForNodeId(nid, tostring(chosenAttr))
								if attrIdx then
									build.spec:SwitchAttributeNode(nid, attrIdx)
								end
							end
						end
					end
				end

			elseif kind == "deallocate_nodes" then
				for _, ref in ipairs(op.nodes or {}) do
					local nid = U.resolveNodeId(ref)
					if nid and build.spec.allocNodes[nid] then
						local node = build.spec.nodes[nid]
						node.alloc = false
						build.spec.allocNodes[nid] = nil
						treeChanged = true
					end
				end

			elseif kind == "set_main_skill" or kind == "add_skill_group" then
				local gemList = {}
				local primarySpec = op.active_skill or op.skill
				if primarySpec then
					if type(primarySpec) == "string" and (op.level or op.quality) then
						primarySpec = {
							name = primarySpec,
							level = tonumber(op.level) or 20,
							quality = tonumber(op.quality) or 0,
						}
					end
					gemList[#gemList + 1] = M.makeGemInstance(primarySpec)
				end
				for _, sg in ipairs(op.supports or {}) do
					gemList[#gemList + 1] = M.makeGemInstance(sg)
				end
				for _, g in ipairs(op.gems or {}) do
					gemList[#gemList + 1] = M.makeGemInstance(g)
				end
				local group = {
					label = tostring(op.label or ""),
					enabled = op.enabled ~= false,
					includeInFullDPS = op.include_in_full_dps ~= false,
					mainActiveSkill = tonumber(op.main_active_skill) or 1,
					mainActiveSkillCalcs = tonumber(op.main_active_skill) or 1,
					gemList = gemList,
				}
				if op.set1 ~= nil then group.set1 = op.set1 and true or false end
				if op.set2 ~= nil then group.set2 = op.set2 and true or false end
				if op.count and gemList[1] then gemList[1].count = tonumber(op.count) end
				if op.skill_part and gemList[1] then
					gemList[1].skillPart = tonumber(op.skill_part)
					gemList[1].skillPartCalcs = tonumber(op.skill_part)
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
				local sgl = build.skillsTab.socketGroupList
				if type(sgl) == "table" then
					for i = #sgl, 1, -1 do sgl[i] = nil end
				else
					sgl = {}
					build.skillsTab.socketGroupList = sgl
				end
				if build.skillsTab.skillSets and build.skillsTab.activeSkillSetId then
					local activeSet = build.skillsTab.skillSets[build.skillsTab.activeSkillSetId]
					if activeSet then activeSet.socketGroupList = sgl end
				end

			elseif kind == "equip_item" then
				local raw, rarity = buildRawItemText(op)
				local item = new("Item"):Item(raw, rarity, true)
				applyItemEnhancements(item, op)
				build.itemsTab:AddItem(item, true)
				local slotName = op.slot or item:GetPrimarySlot()
				local targetSlot = (slotName and build.itemsTab.slots[slotName]) or nil
				if not targetSlot then
					for _, slot in ipairs(build.itemsTab.orderedSlots) do
						if not slot.nodeId and build.itemsTab:IsItemValidForSlot(item, slot.slotName) then
							targetSlot = slot
							break
						end
					end
				end
				local prevItemId = targetSlot and targetSlot.selItemId or 0
				if targetSlot then targetSlot:SetSelItemId(item.id) end
				pruneReplacedItem(prevItemId, item.id)
				itemsChanged = true

			elseif kind == "equip_jewel" then
				if treeChanged then
					build.spec:BuildAllDependsAndPaths()
					treeChanged = false
				end
				if build.itemsTab.UpdateSockets then build.itemsTab:UpdateSockets() end
				local targetNodeId = nil
				if op.node_id ~= nil then
					targetNodeId = U.resolveNodeId(op.node_id)
				else
					local allocSockets = U.getAllocatedJewelSockets()
					if op.socket_index then
						targetNodeId = allocSockets[tonumber(op.socket_index)]
					else
						for _, sid in ipairs(allocSockets) do
							local sock = build.itemsTab.sockets and build.itemsTab.sockets[sid]
							if sock and (not sock.selItemId or sock.selItemId == 0) then
								targetNodeId = sid
								break
							end
						end
						targetNodeId = targetNodeId or allocSockets[1]
					end
				end
				if not targetNodeId or not build.itemsTab.sockets or not build.itemsTab.sockets[targetNodeId] then
					error("No allocated jewel socket available for equip_jewel (allocate a Jewel Socket node first)")
				end
				local raw, rarity = buildRawItemText(op)
				local item = new("Item"):Item(raw, rarity, true)
				applyItemEnhancements(item, op)
				build.itemsTab:AddItem(item, true)
				build.itemsTab.sockets[targetNodeId]:SetSelItemId(item.id)
				if build.spec and build.spec.jewels then build.spec.jewels[targetNodeId] = item.id end
				if build.itemsTab.UpdateSockets then build.itemsTab:UpdateSockets() end
				itemsChanged = true

			elseif kind == "unequip_slot" then
				local slotName = op.slot
				if slotName and build.itemsTab.slots[slotName] then
					build.itemsTab.slots[slotName]:SetSelItemId(0)
					itemsChanged = true
				end

			elseif kind == "set_quest_rewards" then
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
				if op.preset then
					local p = tostring(op.preset):lower()
					if p == "pinnacle_boss" or p == "pinnacle" then
						applyConfigKeyVal(cfgSet, "resistancePenalty", -60)
						applyConfigKeyVal(cfgSet, "enemyIsBoss", "Pinnacle")
						applyConfigKeyVal(cfgSet, "enemyLevel", 82)
					elseif p == "uber_pinnacle" or p == "uber" then
						applyConfigKeyVal(cfgSet, "resistancePenalty", -60)
						applyConfigKeyVal(cfgSet, "enemyIsBoss", "Uber")
						applyConfigKeyVal(cfgSet, "enemyLevel", 82)
					elseif p == "standard_boss" or p == "boss" then
						applyConfigKeyVal(cfgSet, "resistancePenalty", -60)
						applyConfigKeyVal(cfgSet, "enemyIsBoss", "Boss")
						applyConfigKeyVal(cfgSet, "enemyLevel", 82)
					elseif p == "mapping" or p == "clear" or p == "normal" then
						applyConfigKeyVal(cfgSet, "resistancePenalty", -60)
						applyConfigKeyVal(cfgSet, "enemyIsBoss", "None")
						applyConfigKeyVal(cfgSet, "enemyLevel", 82)
					end
					configChanged = true
				end
				for _, k in ipairs(op.unset or {}) do
					applyConfigKeyVal(cfgSet, k, nil)
					configChanged = true
				end
				for k, v in pairs(op.values or {}) do
					applyConfigKeyVal(cfgSet, k, v)
					configChanged = true
				end
				if op.custom_mods ~= nil then
					local txt = tostring(op.custom_mods)
					build.configTab.input.customMods = txt
					if cfgSet then cfgSet.customModsList = { { title = "Default", enabled = true, text = txt } } end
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
					if cfgSet then cfgSet.customModsList = { { title = "Default", enabled = true, text = merged } } end
					configChanged = true
				end

			elseif kind == "set_notes" then
				local rawTxt = tostring(op.text or op.notes or "")
				if build.notesTab and build.notesTab.controls and build.notesTab.controls.edit then
					local editCtrl = build.notesTab.controls.edit
					local finalTxt = rawTxt
					if op.append == true then
						local existing = tostring(editCtrl.buf or "")
						if existing ~= "" and rawTxt ~= "" then
							finalTxt = existing .. "\n\n" .. rawTxt
						elseif existing ~= "" then
							finalTxt = existing
						end
					end
					if editCtrl.SetText then
						editCtrl:SetText(finalTxt)
					else
						editCtrl.buf = finalTxt
					end
					build.notesTab.lastContent = finalTxt
				end
			end
		end

		if treeChanged then
			build.spec:BuildAllDependsAndPaths()
			if build.itemsTab and build.itemsTab.UpdateSockets then
				build.itemsTab:UpdateSockets()
			end
			if build.itemsTab and build.itemsTab.sockets and build.itemsTab.items then
				local allocSockets = U.getAllocatedJewelSockets()
				local allocSet = {}
				for _, sid in ipairs(allocSockets) do
					allocSet[sid] = true
				end
				local activeSeated = {}
				for sid, sock in pairs(build.itemsTab.sockets) do
					local iid = sock and sock.selItemId or 0
					if iid and iid > 0 then
						if allocSet[sid] then
							activeSeated[iid] = true
						else
							sock:SetSelItemId(0)
							if build.spec and build.spec.jewels then
								build.spec.jewels[sid] = nil
							end
							itemsChanged = true
						end
					end
				end
				local order = build.itemsTab.itemOrderList or {}
				for _, sid in ipairs(allocSockets) do
					local sock = build.itemsTab.sockets[sid]
					if sock and (not sock.selItemId or sock.selItemId == 0) then
						for _, iid in ipairs(order) do
							local it = build.itemsTab.items[iid]
							local validJewel = false
							if it and not activeSeated[iid] then
								if sock.slotName and build.itemsTab.IsItemValidForSlot then
									validJewel = build.itemsTab:IsItemValidForSlot(it, sock.slotName) and true or false
								else
									local tLow = tostring(it.type or ""):lower()
									validJewel = (tLow:find("jewel", 1, true) ~= nil)
								end
							end
							if validJewel then
								sock:SetSelItemId(iid)
								if build.spec and build.spec.jewels then
									build.spec.jewels[sid] = iid
								end
								activeSeated[iid] = true
								itemsChanged = true
								break
							end
						end
					end
				end
				if itemsChanged and build.itemsTab.UpdateSockets then
					build.itemsTab:UpdateSockets()
				end
			end
		end
		if itemsChanged then build.itemsTab:PopulateSlots() end
		if configChanged then build.configTab:BuildModList() end
		U.recalculate()
	end

	return { applyPatchOps = applyPatchOps }
end

return M
