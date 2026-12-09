#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓取最近 N 个月的生成式推荐相关论文，补进本论文库。

用法：
  python3 fetch_new.py                # 预览：只打印候选（不下载、不改 index.md）
  python3 fetch_new.py --apply        # 真正入库：下载 PDF + 追加 index.md + 更新 data
  python3 fetch_new.py --months 3     # 抓最近 3 个月（默认 3）
  python3 fetch_new.py --max 40       # 最多入库条数（默认 40）

设计：只做"尽力而为"的自动入库（标题/摘要/作者来自 arXiv，干净；分段按关键词启发式，
机构需你复核）。入库后务必人工核对 index.md 的机构/分段，再跑 gen_site.py。
"""
import os, re, sys, json, time, argparse, urllib.request, urllib.parse
import xml.etree.ElementTree as ET
import datetime as _dt

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'data')
NS = {'a': 'http://www.w3.org/2005/Atom'}
QUERIES = [
    'all:"generative recommendation"',
    'all:"generative recommender"',
    'all:"semantic id" AND all:recommendation',
    'all:"generative retrieval" AND all:recommendation',
    'abs:"generative recommendation"',
]
# 关键词 -> 9 段（按顺序优先匹配）
SECTION_KW = [
    ('Semantic ID', ['semantic id', 'tokeniz', 'codebook', 'quantiz', 'identifier']),
    ('生成式骨干 与 Scaling', ['scaling', 'backbone', 'hstu', 'transformer', 'architecture']),
    ('生成式检索 / 排序方法', ['retrieval', 'rerank', 're-rank', 'beam', 'decod', 'ranking']),
    ('LLM4Rec 与对齐', ['llm', 'language model', 'reasoning', 'align', 'agent', 'prompt']),
    ('长序列建模', ['long sequence', 'long-sequence', 'long-term', 'long user', 'long history']),
    ('工业落地系统', ['industrial', 'production', 'deploy', 'serving', 'system', 'online']),
    ('多模态推荐', ['multimodal', 'multi-modal', 'cross-modal', 'vision', 'image']),
    ('基础设施 / 基础模型', ['attention', 'mixture-of-experts', 'moe', 'inference', 'kv cache', 'memory']),
    ('CTR 训练 / 工程', ['ctr', 'click-through', 'click', 'loss', 'training', 'negative sampling']),
]

def norm(s):
    return re.sub(r'[^0-9a-z一-鿿]+', '', str(s).lower())

def existing_titles():
    seen = set()
    with open(os.path.join(HERE, 'index.md'), encoding='utf-8') as f:
        for ln in f:
            m = re.match(r'\| `(.+?)\.pdf`', ln)
            if m:
                seen.add(norm(m.group(1)))
    return seen

def arxiv_fetch(query, max_results=200):
    url = ('https://export.arxiv.org/api/query?search_query=' + urllib.parse.quote(query)
           + '&start=0&max_results=%d&sortBy=submittedDate&sortOrder=descending' % max_results)
    for _ in range(3):
        try:
            return urllib.request.urlopen(url, timeout=45).read()
        except Exception:
            time.sleep(4)
    return None

def classify(text):
    t = text.lower()
    for sec, kws in SECTION_KW:
        if any(k in t for k in kws):
            return sec
    return '生成式检索 / 排序方法'

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--apply', action='store_true')
    ap.add_argument('--months', type=int, default=3)
    ap.add_argument('--max', type=int, default=40)
    args = ap.parse_args()
    cutoff = (_dt.datetime.now() - _dt.timedelta(days=args.months*30)).strftime('%Y-%m-%d')
    exist = existing_titles()
    seen = {}
    for q in QUERIES:
        data = arxiv_fetch(q)
        if not data:
            continue
        root = ET.fromstring(data)
        for e in root.findall('a:entry', NS):
            aid = e.find('a:id', NS).text.split('/abs/')[-1]
            base = re.sub(r'v\d+$', '', aid)
            if base in seen:
                continue
            pub = e.find('a:published', NS).text[:10]
            if pub < cutoff:
                continue
            title = ' '.join(e.find('a:title', NS).text.split())
            if norm(title) in exist:
                continue
            seen[base] = {
                'id': base, 'pub': pub, 'title': title,
                'summary': ' '.join(e.find('a:summary', NS).text.split()),
                'authors': [a.find('a:name', NS).text.strip() for a in e.findall('a:author', NS)],
            }
        time.sleep(3)
    cands = sorted(seen.values(), key=lambda x: x['pub'], reverse=True)[:args.max]
    print('发现新论文 %d 篇（>= %s，已去重）' % (len(cands), cutoff))
    for c in cands:
        print('  %s | %s | %s' % (c['pub'], c['id'], c['title'][:80]))
    os.makedirs(DATA, exist_ok=True)
    json.dump(cands, open(os.path.join(DATA, '_new_candidates.json'), 'w'), ensure_ascii=False, indent=1)
    print('候选已写入 data/_new_candidates.json')
    if not args.apply:
        print('（预览模式，未改动 index.md / PDF。加 --apply 入库。）')
        return

    # ---- apply ----
    idx_path = os.path.join(HERE, 'index.md')
    idx = open(idx_path, encoding='utf-8').read()
    ADD = _load('added.json'); EN = _load('abstracts_en.json'); AU = _load('authors_B.json')
    NA = _load('new_arxiv.json')
    sec_lines = _section_anchors(idx)
    added_rows = {s: [] for s in sec_lines}
    done = 0
    for c in cands:
        fname = c['title'].replace('/', '-') + '.pdf'
        pdf = os.path.join(HERE, fname)
        try:
            r = urllib.request.urlopen('https://arxiv.org/pdf/%s' % c['id'], timeout=60).read()
            if not r[:5] == b'%PDF-':
                print('  跳过(非PDF):', c['id']); continue
            open(pdf, 'wb').write(r)
        except Exception as ex:
            print('  下载失败:', c['id'], ex); continue
        sec = classify(c['title'] + ' ' + c['summary'])
        au = ', '.join(c['authors'][:12]) + (', et al.' if len(c['authors']) > 12 else '')
        idx_row = '| `%s` | 未标注 | %s | 推荐 | 学术 | %s |' % (fname, c['pub'][:4], _oneline(c))
        added_rows.setdefault(sec, []).append(idx_row)
        ADD[fname] = _dt.datetime.now().strftime('%Y-%m-%d')
        EN[fname] = c['summary']; AU[fname] = ', '.join(c['authors'])
        NA[fname] = 'https://arxiv.org/abs/%s' % c['id']
        done += 1
    # 插入各段表格末尾（在该段落最后一个 |...pdf 行之后）
    lines = idx.split('\n'); out = []
    cur_sec = None
    # 先记录每段插入点：段内最后一条 pdf 行的索引
    n = len(lines)
    last_pdf = {}
    cur = None
    header = re.compile(r'^##\s+(\d+)\.\s*(.+?)\s*$')
    for i, ln in enumerate(lines):
        m = header.match(ln)
        if m:
            cur = m.group(2).strip()
        if cur and re.match(r'\| `.+\.pdf`', ln):
            last_pdf[cur] = i
    # 从后往前插入，避免索引错位
    inserts = {}
    for sec, rows in added_rows.items():
        if sec in last_pdf and rows:
            inserts.setdefault(last_pdf[sec] + 1, []).extend(rows)
    for i in sorted(inserts, reverse=True):
        lines[i:i] = inserts[i]
    open(idx_path, 'w', encoding='utf-8').write('\n'.join(lines))
    for nm, d in [('added.json', ADD), ('abstracts_en.json', EN), ('authors_B.json', AU), ('new_arxiv.json', NA)]:
        json.dump(d, open(os.path.join(DATA, nm), 'w'), ensure_ascii=False, indent=1)
    print('已入库 %d 篇；请人工核对 index.md 的机构/分段，然后运行：python3 gen_site.py' % done)

def _oneline(c):
    return ' ; '.join(k.lower() for k in re.findall(r'[A-Za-z][A-Za-z\-]{3,}', c['title'])[:6]) or 'generative recommendation'

def _load(fn):
    p = os.path.join(DATA, fn)
    try:
        return json.load(open(p, encoding='utf-8'))
    except Exception:
        return {}

def _section_anchors(idx):
    return set(re.findall(r'^##\s+\d+\.\s*(.+?)\s*$', idx, re.M))

if __name__ == '__main__':
    main()
