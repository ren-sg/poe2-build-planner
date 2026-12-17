-- Shared RPC helpers, lookups, and PoB2 state utilities

local M = {}

function M.stripColorCodes(s)
	if not s then return "" end
	return tostring(s):gsub("%^x%x%x%x%x%x%x", ""):gsub("%^%d", ""):gsub("^%s+", ""):gsub("%s+$", "")
end

function M.buildConfigMeta(configOptionsList)
	local configMetaByVar = {}
	local curSection = "General"
	for _, vd in ipairs(configOptionsList or {}) do
		if vd.section then
			curSection = M.stripColorCodes(vd.section)
		elseif vd.var then
			configMetaByVar[vd.var] = {
				var = vd.var,
				section = curSection,
				type = vd.type,
				label = M.stripColorCodes(vd.label or vd.var),
				list = vd.list,
				defaultIndex = vd.defaultIndex,
				defaultState = vd.defaultState,
			}
		end
	end
	return configMetaByVar
end

function M.buildUniquesIndex()
	local uniquesByLowerName = {}
	for slot, list in pairs(data.uniques or {}) do
		if type(list) == "table" then
			for _, rawText in ipairs(list) do
				if type(rawText) == "string" then
					local firstLine = rawText:match("^([^\r\n]+)")
					if firstLine then
						local league = tostring(rawText:match("League:%s*([^\r\n]+)") or ""):gsub("^%s+", ""):gsub("%s+$", "")
						local source = tostring(rawText:match("Source:%s*([^\r\n]+)") or ""):gsub("^%s+", ""):gsub("%s+$", "")
						local srcLow = source:lower()
						local isObtainable = not (
							srcLow:find("no longer obtainable", 1, true)
							or srcLow:find("unobtainable", 1, true)
							or srcLow:find("legacy only", 1, true)
						)
						uniquesByLowerName[firstLine:lower()] = {
							raw = rawText,
							slot = slot,
							league = league,
							source = source,
							is_obtainable = isObtainable,
						}
					end
				end
			end
		end
	end
	return uniquesByLowerName
end

function M.buildRunesIndex()
	local runesByLowerName = {}
	if data.itemMods and data.itemMods.Runes then
		for rname, _ in pairs(data.itemMods.Runes) do
			if type(rname) == "string" then
				runesByLowerName[rname:lower()] = rname
			end
		end
	end
	return runesByLowerName
end

function M.sanitize(v, depth)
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
				local sv = M.sanitize(v[i], depth + 1)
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
					local sv = M.sanitize(val, depth + 1)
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

function M.num(v)
	if type(v) ~= "number" or v ~= v or v == math.huge or v == -math.huge then
		return 0
	end
	return tonumber(string.format("%.4f", v))
end

function M.recalculate()
	build.buildFlag = true
	runCallback("OnFrame")
end

function M.resolveClassIds(className, ascendancyName)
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

function M.resolveNodeId(ref)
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

function M.getAllocatedJewelSockets()
	local ids = {}
	if build.spec and build.spec.allocNodes then
		for nid, nd in pairs(build.spec.allocNodes) do
			if type(nid) == "number" and type(nd) == "table" and nd.type == "Socket" then
				ids[#ids + 1] = nid
			end
		end
	end
	table.sort(ids)
	return ids
end

function M.countUnparsedBuildLines()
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

return M
