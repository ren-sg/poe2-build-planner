-- Shared ETL helpers for PoE2 First-Principles Research Workbench
-- Handles JSON sanitization, ModParser auditing, and Current-variant / league / obtainability classification.

local dkjson = require("dkjson")

local M = {}

function M.sanitize(v, depth)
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

function M.jsonLine(tbl)
	return dkjson.encode(M.sanitize(tbl))
end

function M.openWriter(outDir, filename)
	local path = outDir .. "/" .. filename
	local f, err = io.open(path, "w")
	if not f then
		error("Failed to open " .. path .. ": " .. tostring(err))
	end
	return f
end

function M.slugify(s)
	s = tostring(s or ""):lower()
	s = s:gsub("[^a-z0-9]+", "_")
	s = s:gsub("^_+", ""):gsub("_+$", "")
	return s
end

-- Resolve PoB range syntax like (10-20) or (1.5-2.5) to midpoint for ModParser check
function M.resolveRanges(line)
	if type(line) ~= "string" then
		return ""
	end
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
function M.loadExplicitUnsupported()
	local explicitUnsupported = {}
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
	return explicitUnsupported
end

function M.makeModAuditor(explicitUnsupported)
	local function isExplicitUnsupported(line)
		local lower = tostring(line or ""):lower():gsub("^%s+", ""):gsub("%s+$", "")
		if explicitUnsupported[lower] then
			return true
		end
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
						tags[#tags + 1] = M.sanitize(t, 2)
					end
				end
				local val = m.value
				if type(val) == "table" and val.mod then
					val = {
						nested_mod = val.mod.name,
						nested_type = val.mod.type,
						nested_value = M.sanitize(val.mod.value, 2),
					}
				else
					val = M.sanitize(val, 2)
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
		local cleaned = M.resolveRanges(rawLine)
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
		local cleaned = M.resolveRanges(rawLine)
		if cleaned == "" then
			return "SUPPORTED", nil, {}
		end
		local ok, modList, extra = pcall(modLib.parseMod, cleaned)
		if not ok then
			return "UNSUPPORTED_UNPARSED", cleaned, {}
		end
		return classifyModLine(rawLine, modList, extra)
	end

	return {
		compactModAst = compactModAst,
		classifyModLine = classifyModLine,
		parseLineWithModParser = parseLineWithModParser,
	}
end

-- Detect whether a unique's variantList represents patch/legacy history (e.g. "0.2.0", "Pre 0.3.0", "Current")
function M.isVersionVariantName(vname)
	local s = tostring(vname or ""):lower():gsub("^%s+", ""):gsub("%s+$", "")
	if s == "current" then
		return true
	end
	if s:match("^pre%s+%d") or s:match("^%d+%.%d+") or s:find("legacy", 1, true) then
		return true
	end
	return false
end

function M.extractUniqueLeagueMeta(rawText, item)
	local league = (item and item.league) or rawText:match("League:%s*([^\r\n]+)") or ""
	local source = (item and item.source) or rawText:match("Source:%s*([^\r\n]+)") or ""
	league = tostring(league):gsub("^%s+", ""):gsub("%s+$", "")
	source = tostring(source):gsub("^%s+", ""):gsub("%s+$", "")

	local srcLow = source:lower()
	local isObtainable = not (
		srcLow:find("no longer obtainable", 1, true)
		or srcLow:find("unobtainable", 1, true)
		or srcLow:find("legacy only", 1, true)
	)

	local variants = (item and item.variantList) or {}
	local hasLegacyVariants = false
	local currentVariantIdx = (item and item.variant) or nil
	local currentVariantName = nil

	if type(variants) == "table" and #variants > 0 then
		local versionCount = 0
		local explicitCurrentIdx = nil
		for i, vn in ipairs(variants) do
			if M.isVersionVariantName(vn) then
				versionCount = versionCount + 1
				if tostring(vn):lower():gsub("^%s+", ""):gsub("%s+$", "") == "current" then
					explicitCurrentIdx = i
				end
			end
		end
		if versionCount > 0 then
			hasLegacyVariants = true
			currentVariantIdx = explicitCurrentIdx or currentVariantIdx or #variants
		end
		if currentVariantIdx and variants[currentVariantIdx] then
			currentVariantName = tostring(variants[currentVariantIdx])
		end
	end

	return {
		league = league,
		source = source,
		is_obtainable = isObtainable,
		has_legacy_variants = hasLegacyVariants,
		current_variant_index = currentVariantIdx,
		current_variant_name = currentVariantName,
	}
end

function M.shouldIncludeUniqueModLine(ml, leagueMeta)
	if not leagueMeta or not leagueMeta.has_legacy_variants then
		return true
	end
	if type(ml.variantList) ~= "table" or next(ml.variantList) == nil then
		return true
	end
	local curIdx = leagueMeta.current_variant_index
	if curIdx and ml.variantList[curIdx] then
		return true
	end
	return false
end

return M
