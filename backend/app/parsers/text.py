from app.domain.models import InputError
import re


def decode_pdms_text(value: str) -> str:
    """Decode the legacy &~ GB2312 seven-bit font run, preserving plain text."""
    def restore(match):
        encoded = match[1].rstrip()
        try:
            if any(not 0x21 <= ord(char) <= 0x7e for char in encoded):
                raise ValueError('invalid seven-bit font code')
            return bytes(ord(char) + 0x80 for char in encoded).decode('gb2312')
        except (ValueError, UnicodeError) as error:
            raise InputError('IDF 旧版中文 &~ 字体编码无效，请核对导出文件。') from error
    return re.sub(r'&~(.*?)(?: &|$)', restore, value)


def decode_text(data: bytes) -> str:
    if b'\x00' in data:
        raise InputError('仅支持 ASCII／文本 IDF，二进制 IDF 请先从 PDMS 导出为文本。')
    for encoding in ('utf-8-sig', 'gb18030'):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise InputError('无法读取文件编码，请使用 UTF-8 或 GB18030 文本。')
