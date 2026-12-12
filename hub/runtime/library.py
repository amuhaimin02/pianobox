"""Extract sample archives and check the roots of their SFZ references."""

import re
import shutil
import time
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

import libarchive

RESERVE = 256 * 1024 * 1024
MAX_ENTRIES = 150_000
MAX_DEFINITION = 16 * 1024 * 1024
UNREADABLE = "This file isn’t a readable ZIP, RAR, 7z, or TAR archive."
COMPOUND_SUFFIXES = (
    ".tar.gz", ".tar.bz", ".tar.bz2", ".tar.xz", ".tar.zst", ".tar.lz4",
    ".tar.lzma", ".tar.lzo", ".tar.lz", ".tar.z",
)
DRIVE = re.compile(r"^[a-zA-Z]:")
TOP_WHITESPACE = " \t\r\n"
VALUE_SPACE = " \t"
TRIM_CHARS = " \r\t\n\f\v"


_SPACE_CACHE = {}
SPACE_CACHE_SECONDS = 1.0


def check_space(directory, count):
    key = str(directory)
    now = time.monotonic()
    cached = _SPACE_CACHE.get(key)
    if cached is None or now - cached[0] >= SPACE_CACHE_SECONDS:
        free = shutil.disk_usage(directory).free
        _SPACE_CACHE[key] = (now, free)
    else:
        free = cached[1]
    if free < count + RESERVE:
        raise ValueError("There isn’t enough free space to add this file. Free some space and try again.")


def safe_name(value):
    """Return a safe single path component for a sample archive name, or an empty string."""
    name = str(value or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    if name in (".", "..") or not re.fullmatch(r"[^/\\\x00-\x1f]{1,240}", name):
        return ""
    return name


def url_name(url):
    path = urlsplit(str(url or "").strip()).path
    return safe_name(unquote(path.rsplit("/", 1)[-1]))


def archive_name(url):
    """Return a display name for an HTTP(S) download URL."""
    if not isinstance(url, str):
        raise ValueError("Enter a link that starts with http:// or https://.")
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("Enter a link that starts with http:// or https://.")
    return url_name(url) or "Download"


def display_name(value, fallback="Archive"):
    """Return a friendly archive name from an uploaded or downloaded filename."""
    name = safe_name(value) or fallback
    lower = name.lower()
    for suffix in COMPOUND_SUFFIXES:
        if lower.endswith(suffix):
            stem = name[:-len(suffix)].strip()
            return stem or fallback
    stem = Path(name).stem.strip()
    return stem or fallback


def response_name(response, fallback):
    """Return the best filename from a download response, after redirects."""
    headers = getattr(response, "headers", None)
    get_filename = getattr(headers, "get_filename", None)
    name = safe_name(get_filename()) if callable(get_filename) else ""
    if not name:
        geturl = getattr(response, "geturl", None)
        name = url_name(geturl()) if callable(geturl) else ""
    return name or fallback


def archive_path(name):
    path = PurePosixPath(name.replace("\\", "/"))
    if (path.is_absolute() or not path.parts or ".." in path.parts
            or DRIVE.match(path.parts[0]) or any(ord(char) < 32 for char in name)):
        raise ValueError("This archive contains a file that can’t be safely unpacked.")
    return path


def extract(source, destination, progress):
    destination.mkdir(mode=0o750)
    created_dirs = {destination}

    def make_dir(path):
        if path in created_dirs:
            return
        path.mkdir(mode=0o750, parents=True, exist_ok=True)
        cursor = path
        while cursor not in created_dirs:
            created_dirs.add(cursor)
            if cursor.parent == cursor:
                break
            cursor = cursor.parent

    extracted = count = 0
    try:
        with libarchive.file_reader(str(source), format_name="all", filter_name="all") as archive:
            for count, item in enumerate(archive, 1):
                if count > MAX_ENTRIES:
                    raise ValueError("This archive has too many files to import.")
                name = item.pathname
                if name.rstrip("/") in ("", "."):
                    if item.isdir:
                        continue
                    raise ValueError("This archive has an unexpected file at its top level.")
                relative = archive_path(name)
                if item.issym or item.islnk or not (item.isdir or item.isfile):
                    raise ValueError("This archive contains a file type that can’t be used.")
                if relative.parts[0] == "__MACOSX" or relative.name == ".DS_Store":
                    continue
                target = destination.joinpath(*relative.parts)
                if item.isdir:
                    make_dir(target)
                    continue
                make_dir(target.parent)
                check_space(destination, max(0, item.size or 0))
                with target.open("xb") as stream:
                    for block in item.get_blocks():
                        check_space(destination, len(block))
                        stream.write(block)
                        extracted += len(block)
                        progress(count, extracted)
                target.chmod(0o640)
                progress(count, extracted)
    except libarchive.ArchiveError as error:
        raise ValueError(UNREADABLE) from error
    return count


def within(root, base, value):
    value = value.replace("\\", "/")
    if value.startswith("/") or DRIVE.match(value):
        raise ValueError("A sample definition points outside the archive.")
    path = (base / value).resolve()
    if not path.is_relative_to(root):
        raise ValueError("A sample definition points outside the archive.")
    return path


def _identifier_char(char):
    return (char == "_" or "0" <= char <= "9"
            or "a" <= char <= "z" or "A" <= char <= "Z")


def _identifier(value):
    return bool(value) and all(_identifier_char(char) for char in value)


def _trim(value):
    return value.strip(TRIM_CHARS)


def _expand(value, definitions):
    """Expand $variables the way sfizz does, including prefix matches."""
    for _ in range(64):
        expanded = []
        substitutions = 0
        index = 0
        while index < len(value):
            char = value[index]
            index += 1
            if char != "$":
                expanded.append(char)
                continue
            substitutions += 1
            name = ""
            found = None
            while index < len(value) and _identifier_char(value[index]):
                name += value[index]
                index += 1
                if name in definitions:
                    found = name
                    break
            if found is not None:
                expanded.append(definitions[found])
        value = "".join(expanded)
        if len(value) > 1024 * 1024:
            raise ValueError("A sample definition uses a path that is too long.")
        if substitutions == 0:
            return value
    raise ValueError("A sample definition uses a path that refers to itself.")


def validate(root, entry, included=None):
    """Follow sfizz's parsing of includes, default paths, and sample opcodes.

    The pinned sfizz 1.2.3 only opens files through #include and sample
    resolution. Revisit this when the pinned sampler version changes. When
    included is a set, add every other file pulled in through #include.
    """
    root = root.resolve()
    entry = entry.resolve()
    base = entry.parent
    definitions = {}
    missing = set()
    regions = samples = include_count = 0
    default_path = ""
    global_sample = master_sample = group_sample = region_sample = None
    header = None
    text_cache = {}
    within_cache = {}
    seen_samples = set()
    case_cache = {}

    def resolve_within(base_dir, value):
        key = (str(base_dir), value)
        if key in within_cache:
            result = within_cache[key]
            if isinstance(result, ValueError):
                raise result
            return result
        try:
            result = within(root, base_dir, value)
        except ValueError as error:
            within_cache[key] = error
            raise
        within_cache[key] = result
        return result

    def check_sample(value):
        candidate = default_path + value.replace("\\", "/")
        target = resolve_within(base, candidate)
        if target in seen_samples:
            return
        seen_samples.add(target)
        if not target.is_file() and not case_match(root, target, case_cache):
            missing.add(str(target.relative_to(root)))

    def flush_header():
        nonlocal regions, samples, region_sample
        if header != "region":
            return
        effective = region_sample
        if effective is None:
            effective = group_sample
        if effective is None:
            effective = master_sample
        if effective is None:
            effective = global_sample
        region_sample = None
        regions += 1
        if effective is None:
            return
        samples += 1
        if not effective.startswith("*"):
            check_sample(effective)

    def start_header(name):
        nonlocal header, region_sample, default_path
        nonlocal global_sample, master_sample, group_sample
        flush_header()
        header = name
        region_sample = None
        if name == "control":
            default_path = ""
        elif name == "global":
            # sfizz also clears group and master defaults with a new global block.
            global_sample = master_sample = group_sample = None
        elif name == "master":
            master_sample = group_sample = None
        elif name == "group":
            group_sample = None

    def visit(path, ancestors):
        if path in ancestors or len(ancestors) >= 64:
            raise ValueError("A sample definition includes itself or is nested too deeply.")
        if path in text_cache:
            text = text_cache[path]
        else:
            if path.stat().st_size > MAX_DEFINITION:
                raise ValueError("A sample definition is too large.")
            data = path.read_bytes()
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("cp1252", errors="replace")
            text_cache[path] = text

        def skip_to_newline(index):
            newline = text.find("\n", index)
            return len(text) if newline < 0 else newline

        def skip_spaces(index):
            while index < len(text) and text[index] in VALUE_SPACE:
                index += 1
            return index

        def skip_space_comments(index):
            while index < len(text):
                if text[index] in TOP_WHITESPACE:
                    index += 1
                elif text.startswith("//", index):
                    newline = text.find("\n", index + 2)
                    index = len(text) if newline < 0 else newline + 1
                elif text.startswith("/*", index):
                    end = text.find("*/", index + 2)
                    if end < 0:
                        return len(text)
                    index = end + 2
                else:
                    break
            return index

        def line_limit(index):
            limit = index
            while limit < len(text):
                char = text[limit]
                if char in "\r\n" or (char == "/" and limit + 1 < len(text)
                                      and text[limit + 1] in "/*"):
                    break
                limit += 1
            return limit

        def value_end(index):
            # sfizz reads up to the end of the line or a comment, then stops
            # before a following opcode, header, or directive.
            limit = line_limit(index)
            end = index
            while end < limit:
                following = end + 1
                stop = False
                char = text[end]
                if char == "<":
                    stop = True
                elif char in VALUE_SPACE:
                    while following < limit and text[following] in VALUE_SPACE:
                        following += 1
                    if following == limit:
                        stop = True
                    elif text[following] == "<":
                        stop = True
                    elif text[following] == "#":
                        directive_end = following + 1
                        while directive_end < limit and _identifier_char(text[directive_end]):
                            directive_end += 1
                        if text[following + 1:directive_end] in ("define", "include"):
                            stop = True
                    elif _identifier_char(text[following]):
                        opcode_end = following + 1
                        while opcode_end < limit and (
                                _identifier_char(text[opcode_end]) or text[opcode_end] == "$"):
                            opcode_end += 1
                        if opcode_end < limit and text[opcode_end] == "=":
                            stop = True
                if stop:
                    break
                end = following
            return end

        def parse_directive(index):
            nonlocal include_count
            index += 1
            name_start = index
            while index < len(text) and _identifier_char(text[index]):
                index += 1
            directive = text[name_start:index]
            if directive == "define":
                index = skip_spaces(index)
                if index >= len(text) or text[index] != "$":
                    return skip_to_newline(index)
                index += 1
                name_start = index
                while index < len(text) and _identifier_char(text[index]):
                    index += 1
                if index == name_start:
                    return skip_to_newline(index)
                name = text[name_start:index]
                index = skip_spaces(index)
                value_start = index
                limit = line_limit(index)
                value = text[value_start:limit].rstrip(VALUE_SPACE)
                cut = next((position for position, char in enumerate(value)
                            if char in VALUE_SPACE), -1)
                if cut >= 0:
                    definitions[name] = value[:cut]
                    index = value_start + cut
                else:
                    definitions[name] = value
                    index = limit
                return index
            if directive == "include":
                index = skip_spaces(index)
                if index >= len(text) or text[index] != '"':
                    return skip_to_newline(index)
                path_start = index + 1
                index = path_start
                while index < len(text) and text[index] not in '"\r\n':
                    index += 1
                if index >= len(text) or text[index] != '"':
                    return skip_to_newline(index)
                include_path = text[path_start:index]
                index += 1
                include_count += 1
                if include_count > 10000:
                    raise ValueError("A sample definition includes itself or is nested too deeply.")
                target = resolve_within(base, _expand(include_path, definitions))
                if included is not None and target != path:
                    included.add(target)
                if not target.is_file():
                    missing.add(str(target.relative_to(root)))
                else:
                    visit(target, ancestors | {path})
                return index
            return skip_to_newline(index)

        def parse_header(index):
            index += 1
            name_start = index
            while index < len(text) and text[index] not in "\r\n>":
                index += 1
            if index >= len(text) or text[index] != ">":
                return skip_to_newline(index)
            name = text[name_start:index]
            index += 1
            if not _identifier(name):
                return skip_to_newline(index)
            start_header(name)
            return index

        def parse_opcode(index):
            nonlocal region_sample, global_sample, master_sample, group_sample, default_path
            start = index
            while index < len(text) and (_identifier_char(text[index]) or text[index] == "$"):
                index += 1
            if index == start:
                return skip_to_newline(index)
            if index >= len(text) or text[index] != "=":
                return skip_to_newline(index)
            raw_name = text[start:index]
            index += 1
            name = _expand(raw_name, definitions)
            if not _identifier(name):
                return skip_to_newline(index)
            if name == "base64data":
                while index < len(text) and text[index] not in "<#":
                    index += 1
                return index
            end = value_end(index)
            raw_value = text[index:end]
            if name in ("sample", "default_path"):
                value = _trim(_expand(raw_value, definitions))
            else:
                value = _trim(raw_value)
            if header == "control" and name == "default_path":
                default_path = value.replace("\\", "/")
            elif name == "sample" and value:
                if header == "region":
                    region_sample = value
                elif header == "global":
                    global_sample = value
                elif header == "master":
                    master_sample = value
                elif header == "group":
                    group_sample = value
            return end

        index = 0
        while index < len(text):
            index = skip_space_comments(index)
            if index >= len(text):
                break
            char = text[index]
            if char == "#":
                index = parse_directive(index)
            elif char == "<":
                index = parse_header(index)
            else:
                index = parse_opcode(index)

    visit(entry, set())
    flush_header()
    if missing:
        raise ValueError(f"This definition is missing {len(missing)} sample file"
                         f"{'s' if len(missing) != 1 else ''}.")
    if regions == 0 or samples == 0:
        raise ValueError("This definition doesn’t contain any playable sounds. "
                         "It may be a support file used by another definition.")


def case_match(root, target, cache=None):
    key = str(target) if cache is not None else None
    if cache is not None and key in cache:
        return cache[key]
    current = root
    result = False
    for piece in target.relative_to(root).parts:
        direct = current / piece
        if direct.exists():
            current = direct
        elif current.is_dir():
            matches = [entry for entry in current.iterdir() if entry.name.casefold() == piece.casefold()]
            if len(matches) != 1:
                result = False
                break
            current = matches[0]
        else:
            result = False
            break
    else:
        result = current.is_file() and current.resolve().is_relative_to(root)
    if cache is not None:
        cache[key] = result
    return result


def discover(root, progress):
    candidates = []
    paths = [path for path in root.rglob("*")
             if path.suffix.lower() == ".sfz" and path.is_file()]
    paths.sort()
    included = set()
    for path in paths:
        relative = path.relative_to(root).as_posix()
        progress()
        try:
            validate(root, path, included)
            error = None
        except (OSError, ValueError) as problem:
            error = str(problem)
        candidates.append((path, {"path": relative, "error": error}))
    # An included file's paths resolve from its includer, so it can fail
    # standalone while the includer plays; only list it when it stands alone.
    included_keys = {str(target).casefold() for target in included}
    entries = [entry for path, entry in candidates
               if entry["error"] is None
               or str(path.resolve()).casefold() not in included_keys]
    if not entries:
        raise ValueError("This archive doesn’t contain any sample definitions.")
    return entries
