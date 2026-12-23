"""Safe, ordered presentation of official filing paragraphs and table structure."""
import re
from lxml import html

def clean(text):
    return re.sub(r'[\t\r\n\u00a0 ]+', ' ', text or '').strip()

def span(element, key):
    try: return max(1, min(100, int(element.get(key, 1))))
    except (TypeError, ValueError): return 1

def blocks(content):
    try: root=html.fromstring(content, parser=html.HTMLParser(no_network=True))
    except (ValueError, TypeError): return []
    for el in root.xpath('//script|//style|//head|//noscript'):
        el.drop_tree()
    result=[]
    def walk(el):
        tag=el.tag.lower() if isinstance(el.tag,str) else ''
        if tag=='table':
            rows=[]
            for row in el.xpath('./tr|./thead/tr|./tbody/tr|./tfoot/tr'):
                cells=[{'text':clean(cell.text_content()),'header':cell.tag=='th' or row.getparent().tag=='thead',
                        'rowSpan':span(cell,'rowspan'),'colSpan':span(cell,'colspan')}
                       for cell in row.xpath('./td|./th')]
                if cells: rows.append(cells)
            if rows: result.append({'type':'table','rows':rows})
            return
        if tag in ('p','h1','h2','h3','h4','h5','li','pre','caption') and not el.xpath('.//table|.//p|.//li'):
            value=clean(el.text_content())
            if value: result.append({'type':'heading' if tag.startswith('h') else 'paragraph','text':value})
            return
        if not isinstance(el.tag,str): return
        if not el.xpath('.//p|.//div|.//table|.//h1|.//h2|.//h3|.//h4|.//li') and tag not in ('html','body'):
            value=clean(el.text_content())
            if value: result.append({'type':'paragraph','text':value})
            return
        if clean(el.text): result.append({'type':'paragraph','text':clean(el.text)})
        for child in el:
            walk(child)
            if clean(child.tail): result.append({'type':'paragraph','text':clean(child.tail)})
    walk(root.find('body') if root.tag=='html' and root.find('body') is not None else root)
    return result
