"""Make safe file names. Non-English letters (Chinese, Japanese, ...) are kept."""
import re
import unicodedata

def sanitize(filename, max_length=255):
    """A safe file name, at most max_length bytes.

    Characters Windows does not allow (< > : " / \\ | ? *) become full-width look-alikes.
    Control characters and dots/spaces at the start or end are removed.
    """
    if not filename:
        return "unnamed"
    
    # One standard form for accented letters
    filename = unicodedata.normalize('NFC', filename)
    
    replacements = {
        '<': '＜',
        '>': '＞',
        ':': '：',
        '"': '＂',
        '/': '／',
        '\\': '＼',
        '|': '｜',
        '?': '？',
        '*': '＊',
    }
    
    for char, replacement in replacements.items():
        filename = filename.replace(char, replacement)
    
    # Remove control characters
    filename = ''.join(char for char in filename if ord(char) >= 32 and not (127 <= ord(char) <= 159))
    
    filename = filename.strip('. ')
    filename = re.sub(r'\s+', ' ', filename)
    
    if not filename:
        return "unnamed"
    
    # Cut to max_length bytes. 'ignore' drops a letter that was cut in half.
    filename = filename.encode('utf-8')[:max_length].decode('utf-8', 'ignore')
    filename = filename.strip('. ')
    
    return filename if filename else "unnamed"


def sanitize_path(path):
    """sanitize() each part of a path. A Windows drive (C:) is kept."""
    if not path:
        return ""
    
    parts = path.replace('\\', '/').split('/')
    
    sanitized_parts = []
    for i, part in enumerate(parts):
        # Keep a drive (C:) or the empty start of an absolute or network path
        if i == 0 and (part.endswith(':') or not part):
            sanitized_parts.append(part)
        else:
            sanitized_parts.append(sanitize(part))
    
    # Join with the separator the path used
    if '\\' in path:
        return '\\'.join(sanitized_parts)
    else:
        return '/'.join(sanitized_parts)
