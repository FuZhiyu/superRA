/*! MIT License

Copyright (c) 2026 Mejistus

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/
/*! hatex v1.11.2 — LaTeX to HTML in the browser. MIT License. Built from src/ by scripts/build.mjs. */
(function (window) {
// ── src/tikz-nn.js ──
// TikZ preamble for neural-network diagrams.
//
// It is added to a picture's preamble automatically when the picture uses any
// nn* style or the \usennstyles marker, so posts can draw architectures without
// carrying a preamble around:
//
//   \begin{tikzpicture}[nn]
//     \node[nnconv] (c1) {Conv 3×3\\64};
//     \node[nnpool, right=of c1] (p1) {Max pool};
//     \draw[nnflow] (c1) -- (p1);
//   \end{tikzpicture}
//
// Styles: nnconv nnpool nnfc nnact nnnorm nnattn nnembed nnout nndata nnloss
//         (layers), nnenc nndec (encoder / decoder trapezia), nnfeat (a
//         feature vector), nnflow nnskip nnback (arrows), nngroup nnbrace
//         (grouping), and the pic "nnfeatmap" for a 3-D feature-map block.
(function () {
  'use strict';

  window.TIKZ_NN_PREAMBLE = String.raw`
\definecolor{nnconvc}{HTML}{8AAA8C}
\definecolor{nnpoolc}{HTML}{C47C5A}
\definecolor{nnfcc}{HTML}{6E8CA8}
\definecolor{nnactc}{HTML}{C9A227}
\definecolor{nnnormc}{HTML}{9B8AA6}
\definecolor{nnattnc}{HTML}{4F8A8B}
\definecolor{nnembedc}{HTML}{B0836A}
\definecolor{nnoutc}{HTML}{7A9E7E}
\definecolor{nndatac}{HTML}{8A8278}
\definecolor{nnlossc}{HTML}{B3524B}
\definecolor{nnencc}{HTML}{5F80A6}
\definecolor{nndecc}{HTML}{A6707F}
\definecolor{nnfeatc}{HTML}{D29A4A}
\tikzset{
  nn/.style={
    font=\small,
    node distance=8mm and 10mm,
    every node/.append style={align=center},
  },
  nnbox/.style 2 args={
    draw=#1!75!black, fill=#1!18, rounded corners=2pt, align=center,
    inner sep=3pt, minimum width=#2, minimum height=8mm, font=\small,
  },
  nnconv/.style={nnbox={nnconvc}{16mm}},
  nnpool/.style={nnbox={nnpoolc}{14mm}},
  nnfc/.style={nnbox={nnfcc}{16mm}},
  nnact/.style={nnbox={nnactc}{12mm}},
  nnnorm/.style={nnbox={nnnormc}{14mm}},
  nnattn/.style={nnbox={nnattnc}{18mm}},
  nnembed/.style={nnbox={nnembedc}{16mm}},
  nnout/.style={nnbox={nnoutc}{16mm}},
  nnloss/.style={nnbox={nnlossc}{14mm}},
  nndata/.style={
    draw=nndatac!75!black, fill=nndatac!15, align=center, font=\small,
    trapezium, trapezium left angle=70, trapezium right angle=110,
    minimum width=14mm, minimum height=8mm, inner sep=3pt,
  },
  % Encoder and decoder: a trapezium that narrows (encoder) or widens (decoder)
  % along a left-to-right flow. For a downward flow add shape border rotate=180
  % to nnenc and shape border rotate=0 to nndec.
  nncodec/.style={
    draw=#1!75!black, fill=#1!18, align=center, font=\small,
    trapezium, trapezium stretches body, trapezium left angle=72, trapezium right angle=72,
    rounded corners=1.5pt, minimum width=16mm, minimum height=14mm, inner sep=2pt,
  },
  nnenc/.style={nncodec=nnencc, shape border rotate=270},
  nndec/.style={nncodec=nndecc, shape border rotate=90},
  % Feature vector: a column of cells, \node[nnfeat] (z) {$z$}; nnfeat=7 for
  % seven cells (at least 2; an odd count keeps the label inside a cell).
  nnfeat/.style={
    draw=nnfeatc!75!black, fill=nnfeatc!14, align=center, font=\small,
    minimum width=6mm, minimum height=18mm, inner sep=1.5pt,
    path picture={
      \foreach \k in {2,4,...,#1}
        \fill[nnfeatc!36] ($(path picture bounding box.south west)!{(\k-1)/#1}!(path picture bounding box.north west)$)
          rectangle ($(path picture bounding box.south east)!{\k/#1}!(path picture bounding box.north east)$);
      \foreach \k in {1,...,#1}
        \draw[nnfeatc!75!black, line width=0.3pt]
          ($(path picture bounding box.south west)!{\k/#1}!(path picture bounding box.north west)$) --
          ($(path picture bounding box.south east)!{\k/#1}!(path picture bounding box.north east)$);
    },
  },
  nnfeat/.default=5,
  nnsum/.style={
    draw=black!65, fill=white, circle, inner sep=0pt, minimum size=5mm, font=\footnotesize,
  },
  nnflow/.style={-{Stealth[length=2mm,width=1.6mm]}, draw=black!65, thick},
  nnskip/.style={nnflow, dashed, rounded corners=3mm},
  nnback/.style={nnflow, draw=nnlossc!80!black, dashed},
  nnlabel/.style={font=\scriptsize, text=black!60, inner sep=1.5pt},
  nngroup/.style={draw=black!30, dashed, rounded corners=4pt, inner sep=3.5mm},
  nngrouplabel/.style={font=\scriptsize\itshape, text=black!55},
  nnbrace/.style={decorate, decoration={brace, amplitude=4pt, raise=1pt}, draw=black!45},
  % 3-D feature map: \pic[…] (name) {nnfeatmap={w=1.2, h=2, d=0.5, fill=nnconvc, label=64}};
  nnfeatmap/.pic={
    \tikzset{nnfm/.cd, #1}
    \def\w{\pgfkeysvalueof{/tikz/nnfm/w}}
    \def\h{\pgfkeysvalueof{/tikz/nnfm/h}}
    \def\d{\pgfkeysvalueof{/tikz/nnfm/d}}
    \def\c{\pgfkeysvalueof{/tikz/nnfm/fill}}
    \fill[\c!22, draw=\c!70!black] (0,0) rectangle (\w,\h);
    \fill[\c!38, draw=\c!70!black] (0,\h) -- (\d,\h+\d) -- (\w+\d,\h+\d) -- (\w,\h) -- cycle;
    \fill[\c!30, draw=\c!70!black] (\w,0) -- (\w+\d,\d) -- (\w+\d,\h+\d) -- (\w,\h) -- cycle;
    \node[font=\scriptsize, text=black!70] at (\w/2,-0.28) {\pgfkeysvalueof{/tikz/nnfm/label}};
  },
  nnfm/.cd, w/.initial=1.2, h/.initial=2, d/.initial=0.5, fill/.initial=nnconvc, label/.initial={},
}
`;
})();

// ── src/latex.js ──
// LaTeX → HTML renderer for blog posts.
//
// Covers the article-level subset people actually write in posts: sections,
// lists, tabular (booktabs / \hline / \multicolumn / \multirow), figures and
// tables with captions, theorem-like environments, footnotes, \label/\ref,
// \newcommand, verbatim/lstlisting/minted. Math goes to KaTeX, code to Prism.
// Unknown commands degrade to their argument text instead of failing.
//
// Exposes window.parseLatex(source) → HTML string.
(function () {
  'use strict';

  const MATH_ENVS = [
    'equation', 'equation*', 'align', 'align*', 'gather', 'gather*',
    'multline', 'multline*', 'eqnarray', 'eqnarray*', 'alignat', 'alignat*',
    'flalign', 'flalign*', 'displaymath', 'math',
  ];
  const TABULAR_ENVS = ['tabular', 'tabular*', 'tabularx', 'tabulary', 'longtable', 'longtable*'];
  const FLOAT_ENVS = {
    figure: 'figure', 'figure*': 'figure', wrapfigure: 'figure',
    table: 'table', 'table*': 'table',
    algorithm: 'algorithm', 'algorithm*': 'algorithm',
  };
  const LIST_ENVS = { itemize: 'ul', enumerate: 'ol', description: 'dl' };
  const QUOTE_ENVS = ['quote', 'quotation', 'verse'];

  const NAMES = {
    en: {
      figure: 'Figure', table: 'Table', abstract: 'Abstract', proof: 'Proof',
      theorem: 'Theorem', lemma: 'Lemma', corollary: 'Corollary', proposition: 'Proposition',
      definition: 'Definition', remark: 'Remark', example: 'Example', section: 'Section', equation: 'Equation',
      references: 'References', algorithm: 'Algorithm',
    },
    zh: {
      figure: '图', table: '表', abstract: '摘要', proof: '证明',
      theorem: '定理', lemma: '引理', corollary: '推论', proposition: '命题',
      definition: '定义', remark: '注', example: '例', section: '节', equation: '式',
      references: '参考文献', algorithm: '算法',
    },
  };

  const SIZES = {
    tiny: 0.6, scriptsize: 0.7, footnotesize: 0.8, small: 0.9, normalsize: 1,
    large: 1.2, Large: 1.44, LARGE: 1.73, huge: 2.07, Huge: 2.49,
  };
  const DECLARATIONS = {
    bf: ['<strong>', '</strong>'], bfseries: ['<strong>', '</strong>'],
    it: ['<em>', '</em>'], itshape: ['<em>', '</em>'], em: ['<em>', '</em>'],
    sl: ['<em>', '</em>'], slshape: ['<em>', '</em>'],
    tt: ['<code class="latex-tt">', '</code>'], ttfamily: ['<code class="latex-tt">', '</code>'],
    sc: ['<span class="latex-sc">', '</span>'], scshape: ['<span class="latex-sc">', '</span>'],
    sf: ['<span class="latex-sf">', '</span>'], sffamily: ['<span class="latex-sf">', '</span>'],
    rm: ['', ''], rmfamily: ['', ''], upshape: ['', ''], mdseries: ['', ''], normalfont: ['', ''],
  };
  const WRAPPERS = {
    textbf: ['<strong>', '</strong>'], textit: ['<em>', '</em>'], emph: ['<em>', '</em>'],
    textsl: ['<em>', '</em>'], underline: ['<u>', '</u>'], uline: ['<u>', '</u>'],
    texttt: ['<code class="latex-tt">', '</code>'], textsc: ['<span class="latex-sc">', '</span>'],
    textsf: ['<span class="latex-sf">', '</span>'], sout: ['<s>', '</s>'], st: ['<s>', '</s>'],
    hl: ['<mark>', '</mark>'], textsuperscript: ['<sup>', '</sup>'], textsubscript: ['<sub>', '</sub>'],
    natexlab: ['', ''], textrm: ['', ''], textup: ['', ''], textmd: ['', ''], textnormal: ['', ''],
    mbox: ['', ''], hbox: ['', ''], text: ['', ''], fbox: ['<span class="latex-fbox">', '</span>'],
  };
  const SYMBOLS = {
    ldots: '…', dots: '…', textellipsis: '…', textbackslash: '\\', textasciitilde: '~',
    textasciicircum: '^', textbar: '|', textless: '&lt;', textgreater: '&gt;', textbullet: '•',
    textendash: '–', textemdash: '—', textquoteleft: '‘', textquoteright: '’',
    textquotedblleft: '“', textquotedblright: '”', copyright: '©', textcopyright: '©',
    textregistered: '®', texttrademark: '™', S: '§', P: '¶', dag: '†', ddag: '‡',
    pounds: '£', euro: '€', texteuro: '€', textdegree: '°', textperiodcentered: '·',
    quad: '&emsp;', qquad: '&emsp;&emsp;', enspace: '&ensp;', thinspace: '&thinsp;',
    newblock: ' ', newline: '<br>', linebreak: '<br>', par: ' ', hfill: ' ', hfil: ' ', indent: '',
    noindent: '', centering: '', raggedright: '', raggedleft: '', nolinebreak: '',
    maketitle: '', tableofcontents: '', newpage: '', clearpage: '', cleardoublepage: '',
    bigskip: '', medskip: '', smallskip: '', protect: '', relax: '', null: '',
    appendix: '', frontmatter: '', mainmatter: '', backmatter: '', item: '',
    o: 'ø', O: 'Ø', aa: 'å', AA: 'Å', ae: 'æ', AE: 'Æ', oe: 'œ', OE: 'Œ', ss: 'ß', l: 'ł', L: 'Ł',
    TeX: '<span class="latex-logo">T<span class="e">e</span>X</span>',
    LaTeX: '<span class="latex-logo">L<span class="a">a</span>T<span class="e">e</span>X</span>',
    LaTeXe: '<span class="latex-logo">L<span class="a">a</span>T<span class="e">e</span>X&thinsp;2<sub>ε</sub></span>',
    XeTeX: '<span class="latex-logo">X<span class="e">Ǝ</span>T<span class="e">e</span>X</span>',
  };
  // Commands whose arguments are consumed and dropped (preamble / layout noise).
  const DROP_ARGS = {
    title: 1, author: 1, date: 1, thanks: 1, vspace: 1, 'vspace*': 1, hspace: 1, 'hspace*': 1,
    pagestyle: 1, thispagestyle: 1, pagenumbering: 1, setlength: 2, addtolength: 2,
    setcounter: 2, addtocounter: 2, stepcounter: 1, bibliographystyle: 1, bibliography: 1,
    graphicspath: 1, hypersetup: 1, geometry: 1, captionsetup: 1, lstset: 1, setminted: 1,
    usetikzlibrary: 1, addbibresource: 1, printbibliography: 0, phantom: 1,
    vskip: 0, kern: 0, index: 1, nocite: 1, input: 1, include: 1, usepackage: 1,
    documentclass: 1, newenvironment: 3, renewenvironment: 3, linespread: 1, color: 1,
  };
  const ACCENTS = {
    "'": '́', '`': '̀', '^': '̂', '"': '̈', '~': '̃',
    '=': '̄', '.': '̇', u: '̆', v: '̌', H: '̋', c: '̧', r: '̊',
  };

  // Source line markers: "\u0005<line>\u0005" is put at the start of every
  // non-blank source line and ends up as data-line attributes / anchors in the
  // HTML, which is what the editor's source ↔ preview jumps use.
  const MARK_RE = /\u0005(\d+)\u0005/g;
  const stripMarks = (t) => t.replace(MARK_RE, '');
  const lineAnchor = (n) => `<span class="latex-line" data-line="${n}"></span>`;

  const CJK = /[　-〿぀-ヿ㐀-鿿＀-￯]/;
  const SLOT = '\u0001';
  const REF = '\u0002';

  function esc(s) {
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  // "Short(Year)Long" → { short, year }, or null for a plain label.
  function natbibLabel(label) {
    if (!label) return null;
    let l = stripMarks(label).trim();
    if (l[0] === '{' && l[l.length - 1] === '}') l = l.slice(1, -1).trim();
    const m = /^([\s\S]*?)\(([^()]*)\)[\s\S]*$/.exec(l);
    return m && m[1].trim() && m[2].trim() ? { short: m[1].trim(), year: m[2].trim() } : null;
  }

  // ── Low-level scanning helpers ──

  // Read a balanced {...} group starting at or after i (skipping whitespace).
  function readGroup(s, i) {
    let j = i;
    while (j < s.length && /[ \t\n]/.test(s[j])) j++;
    if (s[j] !== '{') return null;
    let depth = 0;
    for (let k = j; k < s.length; k++) {
      const c = s[k];
      if (c === '\\') { k++; continue; }
      if (c === '{') depth++;
      else if (c === '}' && --depth === 0) return { content: s.slice(j + 1, k), end: k + 1 };
    }
    return { content: s.slice(j + 1), end: s.length };
  }

  // Read an optional [...] argument (brace-aware) at or after i.
  function readOptional(s, i) {
    let j = i;
    while (j < s.length && /[ \t]/.test(s[j])) j++;
    if (s[j] !== '[') return null;
    let depth = 0;
    for (let k = j + 1; k < s.length; k++) {
      const c = s[k];
      if (c === '\\') { k++; continue; }
      if (c === '{') depth++;
      else if (c === '}') depth--;
      else if (c === ']' && depth === 0) return { content: s.slice(j + 1, k), end: k + 1 };
    }
    return null;
  }

  // Read a mandatory argument: a {group} or a single token.
  function readArg(s, i) {
    const g = readGroup(s, i);
    if (g) return g;
    let j = i;
    while (j < s.length && /[ \t\n]/.test(s[j])) j++;
    if (j >= s.length) return { content: '', end: j };
    if (s[j] === '\\') {
      const m = /^\\([a-zA-Z]+|.)/.exec(s.slice(j));
      return { content: m[0], end: j + m[0].length };
    }
    return { content: s[j], end: j + 1 };
  }

  // Find the \end{name} matching a \begin{name} whose body starts at i.
  function findEnd(s, name, i) {
    const b = '\\begin{' + name + '}', e = '\\end{' + name + '}';
    let depth = 1, k = i;
    while (k < s.length) {
      const nb = s.indexOf(b, k), ne = s.indexOf(e, k);
      if (ne < 0) break;
      if (nb >= 0 && nb < ne) { depth++; k = nb + b.length; continue; }
      if (--depth === 0) return { bodyEnd: ne, end: ne + e.length };
      k = ne + e.length;
    }
    return { bodyEnd: s.length, end: s.length };
  }

  // Split s at top-level occurrences of a separator matcher, ignoring
  // anything inside braces or nested environments.
  function splitTopLevel(s, matchAt) {
    const parts = [];
    let depth = 0, envDepth = 0, last = 0;
    for (let k = 0; k < s.length; k++) {
      const c = s[k];
      if (c === '{') { depth++; continue; }
      if (c === '}') { depth--; continue; }
      if (c === '\\') {
        if (s.startsWith('\\begin{', k)) { envDepth++; k += 6; continue; }
        if (s.startsWith('\\end{', k)) { envDepth--; k += 4; continue; }
      }
      if (depth === 0 && envDepth === 0) {
        const len = matchAt(s, k);
        if (len) {
          parts.push(s.slice(last, k));
          last = k + len;
          k = last - 1;
          continue;
        }
      }
      if (c === '\\') k++;
    }
    parts.push(s.slice(last));
    return parts;
  }

  // ── Renderer ──

  function parseLatex(source) {
    const ctx = {
      uid: 'tex' + Math.random().toString(36).slice(2, 8),
      slots: [],
      footnotes: [],
      labels: {},
      macros: {},
      katexMacros: {},
      theorems: {
        theorem: { name: 'theorem', counter: 'theorem' }, lemma: { name: 'lemma', counter: 'lemma' },
        corollary: { name: 'corollary', counter: 'corollary' }, proposition: { name: 'proposition', counter: 'proposition' },
        definition: { name: 'definition', counter: 'definition' }, remark: { name: 'remark', counter: 'remark' },
        example: { name: 'example', counter: 'example' }, proof: { name: 'proof', counter: null },
      },
      counters: { section: 0, subsection: 0, subsubsection: 0, figure: 0, table: 0, equation: 0, algorithm: 0 },
      bib: {},
      bibAY: {},  // key → { short, year } for natbib author-year entries
      tikzLibs: new Set(),
      tikzPreamble: [],
      tikzPgfplots: false,
      currentRef: null,
      listDepth: 0,
      names: NAMES.en,
    };

    let s = String(source || '').replace(/\r\n?/g, '\n');
    if (CJK.test(s)) ctx.names = NAMES.zh;
    s = s.split('\n').map((line, i) => line.trim() ? line.replace(/^[ \t]*/, (ws) => `${ws}\u0005${i + 1}\u0005`) : line).join('\n');

    // 1. Verbatim-like content first, before comments or math touch it.
    s = s.replace(/\\begin\{(verbatim\*?|lstlisting|minted)\}([\s\S]*?)\\end\{\1\}/g, (m, env, body) => {
      let lang = '';
      if (env === 'lstlisting') {
        const opt = /^\s*\[([^\]]*)\]/.exec(body);
        if (opt) {
          body = body.slice(opt[0].length);
          const l = /language\s*=\s*\{?([\w+#-]+)/i.exec(opt[1]);
          if (l) lang = l[1];
        }
      } else if (env === 'minted') {
        const opt = /^\s*(\[[^\]]*\])?\s*\{([^}]*)\}/.exec(body);
        if (opt) { body = body.slice(opt[0].length); lang = opt[2]; }
      }
      body = stripMarks(body);
      return slot(ctx, codeBlock(body.replace(/^[ \t]*\n/, '').replace(/\n[ \t]*$/, ''), lang), true);
    });
    s = s.replace(/\\(?:verb\*?|lstinline)([^a-zA-Z\s{])([\s\S]*?)\1/g, (m, d, code) =>
      slot(ctx, '<code>' + esc(stripMarks(code)) + '</code>', false));
    s = s.replace(/\\mintinline\{[^}]*\}\{([^}]*)\}/g, (m, code) => slot(ctx, '<code>' + esc(code) + '</code>', false));

    // 2. Comments (this also removes the "% ---" front matter block).
    s = s.replace(/(^|[^\\])%.*$/gm, '$1');

    // \definecolor{name}{HTML|rgb|RGB}{value}
    userColors = {};
    s = s.replace(/\\definecolor\s*\{([^}]*)\}\s*\{([^}]*)\}\s*\{([^}]*)\}/g, (m, name, model, val) => {
      const v = val.split(',').map(x => parseFloat(x));
      if (/^html$/i.test(model.trim())) userColors[name.trim()] = '#' + val.trim();
      else if (model.trim() === 'rgb' && v.length === 3) userColors[name.trim()] = `rgb(${v.map(x => Math.round(x * 255)).join(',')})`;
      else if (model.trim() === 'RGB' && v.length === 3) userColors[name.trim()] = `rgb(${v.join(',')})`;
      ctx.tikzPreamble.push({ text: m, color: name.trim() });
      return '';
    });

    // TikZ setup commands feed the preamble of every tikzpicture.
    s = s.replace(/\\(tikzset|pgfplotsset|usepgfplotslibrary|tikzstyle)(?![a-zA-Z])/g, (m) => '\u0004' + m);
    {
      let out = '', i = 0, k;
      while ((k = s.indexOf('\u0004', i)) >= 0) {
        out += s.slice(i, k);
        const cmd = /^\u0004\\([a-zA-Z]+)/.exec(s.slice(k));
        let j = k + cmd[0].length;
        if (cmd[1] === 'tikzstyle') {
          // \tikzstyle{name}=[...]
          const g = readGroup(s, j); if (g) j = g.end;
          const eq = /^\s*=\s*/.exec(s.slice(j)); if (eq) j += eq[0].length;
          const o = readOptional(s, j); if (o) j = o.end;
        } else {
          const g = readGroup(s, j); if (g) j = g.end;
        }
        ctx.tikzPreamble.push({ text: stripMarks(s.slice(k + 1, j)) });
        if (cmd[1] !== 'tikzstyle' && cmd[1] !== 'tikzset') ctx.tikzPgfplots = true;
        i = j;
      }
      s = out + s.slice(i);
    }

    // Bibliography numbers are needed before any \cite is rendered. A natbib
    // label, \bibitem[Vaswani et~al.(2017)Vaswani, Shazeer, …]{key} (as in a
    // .bbl file, sometimes wrapped in braces), makes the entry author-year.
    const bibRe = /\\bibitem\s*(?:\[((?:[^[\]{}]|\{(?:[^{}]|\{[^{}]*\})*\})*)\])?\s*\{([^}]*)\}/g;
    for (let b; (b = bibRe.exec(s));) {
      const key = b[2].trim();
      if (ctx.bib[key]) continue;
      ctx.bib[key] = Object.keys(ctx.bib).length + 1;
      const ay = natbibLabel(b[1]);
      if (ay) ctx.bibAY[key] = ay;
    }

    // 3. Preamble: keep only the document body when there is one.
    const docStart = s.indexOf('\\begin{document}');
    if (docStart >= 0) {
      collectDefinitions(ctx, s.slice(0, docStart));
      const bodyStart = docStart + '\\begin{document}'.length;
      const docEnd = s.indexOf('\\end{document}', bodyStart);
      s = s.slice(bodyStart, docEnd < 0 ? s.length : docEnd);
    }
    s = collectDefinitions(ctx, s);

    // TikZ is compiled by real TeX (TikZJax), so it leaves before math does.
    s = extractTikz(ctx, s);

    // 4. Math → KaTeX slots.
    s = extractMath(ctx, s);

    // 5. Line breaks between CJK characters vanish, as with ctex.
    s = s.replace(new RegExp('(' + CJK.source + ')[ \\t]*\\n[ \\t]*(?=(?:\\u0005\\d+\\u0005)?' + CJK.source + ')', 'g'), '$1');

    // Scaling wrappers around tables/figures only matter on paper.
    s = unwrapBoxes(s);

    // 6. Blocks + inline.
    let html = renderBlocks(ctx, s);

    if (ctx.footnotes.length) {
      html += '<div class="latex-footnotes"><ol>' + ctx.footnotes.map((fn, n) =>
        `<li id="${ctx.uid}-fn${n + 1}">${fn} <a href="#${ctx.uid}-fnref${n + 1}" class="latex-fn-back">↩</a></li>`
      ).join('') + '</ol></div>';
    }

    // Resolve slots (they may nest) then cross-references.
    for (let pass = 0; pass < 4 && html.includes(SLOT); pass++) {
      html = html.replace(/\u0001(\d+)\u0001/g, (m, n) => ctx.slots[+n].html);
    }
    html = html.replace(/\u0002([^\u0002]*)\u0002/g, (m, key) => {
      // \autoref / \cref put "@type:key" in front of the number for the type word.
      if (key.startsWith('@type:')) {
        const l = ctx.labels[key.slice(6)];
        const word = l && (ctx.names[l.type] || (ctx.theorems[l.type] && ctx.theorems[l.type].title));
        return word ? esc(word) + '&nbsp;' : '';
      }
      const l = ctx.labels[key];
      return l ? esc(l.num) : '??';
    });
    return html;
  }

  // \resizebox{w}{h}{X}, \scalebox{s}{X}, \adjustbox{opts}{X}, \rotatebox{a}{X} → X
  function unwrapBoxes(s) {
    const re = /\\(resizebox\*?|scalebox|adjustbox|rotatebox)(?![a-zA-Z])/g;
    const skip = { resizebox: 2, 'resizebox*': 2, scalebox: 1, adjustbox: 1, rotatebox: 1 };
    let m;
    while ((m = re.exec(s))) {
      let i = m.index + m[0].length;
      const o = readOptional(s, i); if (o) i = o.end;
      for (let k = 0; k < skip[m[1]]; k++) { const g = readGroup(s, i); if (!g) break; i = g.end; }
      const body = readGroup(s, i);
      if (!body) continue;
      const fit = m[1].startsWith('resizebox') || m[1] === 'adjustbox';
      s = s.slice(0, m.index) +
        (fit ? '\\begin{latexfit}' + body.content + '\\end{latexfit}' : body.content) + s.slice(body.end);
      re.lastIndex = m.index;
    }
    return s;
  }

  // TikZ libraries a picture needs, guessed from what it uses, so posts don't
  // have to remember \usetikzlibrary.
  const TIKZ_LIBS = [
    [/(?:above|below|left|right)\s*=\s*(?:[^,\]\n]*\s+)?of\s|node distance|(?:above|below) (?:left|right)=/, 'positioning'],
    [/-\{|\}-|Stealth|Latex\[|\bTo\[|Circle\]|Bar\]|Square\]|arrows\.meta/, 'arrows.meta'],
    [/\(\$|\$\)|let\s+\\p|\\pgfextra|\bcalc\b/, 'calc'],
    [/\bfit\s*=/, 'fit'],
    [/on background layer|background rectangle|framed\]|show background/, 'backgrounds'],
    [/\b(?:ellipse|diamond|trapezium|regular polygon|star|cylinder|semicircle|kite|dart)\b/, 'shapes.geometric'],
    [/rounded rectangle|cross out|strike out|forbidden sign|\bchamfered rectangle\b/, 'shapes.misc'],
    [/\bcloud\b|\bstarburst\b|\bsignal\b|\btape\b|\bmagnifying glass\b/, 'shapes.symbols'],
    [/rectangle split/, 'shapes.multipart'],
    [/single arrow|double arrow|arrow box/, 'shapes.arrows'],
    [/\bcallout\b/, 'shapes.callouts'],
    [/\bstart chain\b|\bon chain\b|\bjoin\s*=|\bchain\b/, 'chains'],
    [/\\matrix|matrix of (?:nodes|math nodes)/, 'matrix'],
    [/decoration\s*=\s*\{?\s*(?:brace|mirror|bracket)|\bdecorate\b/, 'decorations.pathreplacing'],
    [/decoration\s*=\s*\{?\s*(?:snake|coil|zigzag|bumps|random steps|wave)/, 'decorations.pathmorphing'],
    [/decoration\s*=\s*\{?\s*(?:markings|text along path|text effects)/, 'decorations.markings'],
    [/pattern\s*=/, 'patterns'],
    [/name path|name intersections/, 'intersections'],
    [/canvas is |plane origin|\bz\s*=\s*\{/, '3d'],
    [/drop shadow|copy shadow|circular drop shadow/, 'shadows'],
    [/spy using|spy scope/, 'spy'],
    [/\bedge node\b|\bto\s*\[[^\]]*"/, 'quotes'],
    [/\\tikzmath|\bevaluate\s*=/, 'math'],
    [/\bmindmap\b|\bconcept\b/, 'mindmap'],
    [/\bfolder\b|\bgrow via three points\b/, 'trees'],
    [/\bbarchart\b|\bdatavisualization\b/, 'datavisualization'],
    [/\bpin\b|\blabel distance\b|\bcoordinate label\b/, 'positioning'],
  ];

  function tikzLibrariesFor(code) {
    const found = new Set();
    TIKZ_LIBS.forEach(([re, lib]) => { if (re.test(code)) found.add(lib); });
    return found;
  }

  // tikzpicture / tikzcd → <script type="text/tikz">, which TikZJax (loaded
  // on demand by the page) compiles to SVG in the browser.
  function extractTikz(ctx, s) {
    // One pass in document order: a \usetikzlibrary applies to the pictures
    // after it (as in LaTeX), so adding one later doesn't change the earlier
    // pictures — and their pre-rendered SVGs stay valid.
    return s.replace(/\\usetikzlibrary\s*\{([^}]*)\}|\\begin\{(tikzpicture|tikzcd)\}[\s\S]*?\\end\{\2\}/g, (whole, declared, env) => {
      if (declared !== undefined) {
        declared.split(',').map(x => x.trim()).filter(Boolean).forEach(l => ctx.tikzLibs.add(l));
        return '';
      }
      let m = stripMarks(whole);
      const packages = {};
      if (env === 'tikzcd') packages['tikz-cd'] = '';
      if (ctx.tikzPgfplots || /\\begin\{(axis|semilogxaxis|semilogyaxis|loglogaxis|polaraxis)\}|\\addplot/.test(m)) {
        packages.pgfplots = '';
      }
      // Only colours and macros this picture uses go into its preamble, so an
      // unrelated \definecolor elsewhere doesn't change the hash (and thereby
      // invalidate the pre-rendered SVG).
      const preamble = ctx.tikzPreamble.filter(p =>
        p.color ? new RegExp('(^|[^a-zA-Z0-9])' + p.color.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '([^a-zA-Z0-9]|$)').test(m)
        : p.macro ? new RegExp('\\\\' + p.macro + '(?![a-zA-Z])').test(m)
        : true).map(p => p.text);
      if (/\\(mathbb|mathfrak|text|operatorname|boldsymbol)\b|\\begin\{(align|pmatrix|bmatrix|cases)/.test(m + preamble.join(''))) {
        packages.amsmath = ''; packages.amssymb = '';
      }
      const libs = new Set([...ctx.tikzLibs, ...tikzLibrariesFor(m)]);
      // Neural-network styles ship with the site; pull them in when used.
      if (/\\usennstyles|\bnn(?:conv|pool|fc|act|norm|attn|embed|out|data|loss|enc|dec|codec|feat|sum|flow|skip|back|label|group|grouplabel|brace|box|featmap|fm)\b|\[\s*nn\s*[,\]]/.test(m) && window.TIKZ_NN_PREAMBLE) {
        preamble.unshift(window.TIKZ_NN_PREAMBLE);
        ['positioning', 'arrows.meta', 'calc', 'fit', 'backgrounds', 'shapes.geometric', 'decorations.pathreplacing'].forEach(l => libs.add(l));
      }
      const attrs = [
        libs.size ? `data-tikz-libraries="${esc([...libs].sort().join(','))}"` : '',
        Object.keys(packages).length ? `data-tex-packages="${esc(JSON.stringify(packages))}"` : '',
        preamble.length ? `data-add-to-preamble="${esc(preamble.join('\n'))}"` : '',
      ].filter(Boolean).join(' ');
      const code = m.replace(/\\usennstyles\b/g, '').replace(/<\/(script)/gi, '<\\/$1');
      // The page looks for a pre-rendered notes/tikz/<hash>.svg first and only
      // hands the (inert) script to TikZJax when there is none.
      const hash = fnv1a(attrs + '\n' + code);
      return slot(ctx, `<div class="latex-tikz" data-tikz-hash="${hash}"><script type="text/x-tikz" ${attrs}>${code}</script></div>`, true);
    });
  }

  function fnv1a(str) {
    let h = 0x811c9dc5;
    for (let i = 0; i < str.length; i++) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 0x01000193) >>> 0;
    }
    return h.toString(16).padStart(8, '0');
  }

  function slot(ctx, html, block) {
    ctx.slots.push({ html, block });
    return SLOT + (ctx.slots.length - 1) + SLOT;
  }

  function codeBlock(code, lang) {
    lang = String(lang || '').toLowerCase();
    const P = window.Prism;
    const grammar = P && P.languages[lang];
    const body = grammar ? P.highlight(code, grammar, lang) : esc(code);
    const cls = 'language-' + (grammar ? lang : 'plaintext');
    return `<pre class="${cls}"><code class="${cls}">${body}</code></pre>`;
  }

  // \newcommand / \def / \DeclareMathOperator / \newtheorem → registries.
  function collectDefinitions(ctx, s) {
    const re = /\\(newcommand|renewcommand|providecommand|DeclareMathOperator|def|newtheorem)(\*?)/g;
    let out = '', last = 0, m;
    while ((m = re.exec(s))) {
      let i = m.index + m[0].length;
      const kind = m[1];
      if (kind === 'newtheorem') {
        const env = readGroup(s, i); if (!env) continue;
        i = env.end;
        const shared = readOptional(s, i); if (shared) i = shared.end;
        const title = readGroup(s, i); if (!title) continue;
        i = title.end;
        const within = readOptional(s, i); if (within) i = within.end;
        ctx.theorems[env.content.trim()] = {
          title: title.content.trim(),
          counter: m[2] ? null : (shared ? shared.content.trim() : env.content.trim()),
        };
      } else {
        let name;
        if (kind === 'def') {
          const nm = /^\s*\\([a-zA-Z]+)/.exec(s.slice(i)); if (!nm) continue;
          name = nm[1]; i += nm[0].length;
          while (s[i] && s[i] !== '{') i++;
        } else {
          const g = readArg(s, i); if (!g) continue;
          name = g.content.trim().replace(/^\\/, ''); i = g.end;
        }
        let nargs = 0;
        const n = readOptional(s, i);
        if (n && /^\d$/.test(n.content.trim())) { nargs = +n.content.trim(); i = n.end; }
        const dflt = readOptional(s, i); if (dflt) i = dflt.end;
        const body = readGroup(s, i); if (!body) continue;
        i = body.end;
        const expansion = stripMarks(kind === 'DeclareMathOperator'
          ? `\\operatorname${m[2] ? '*' : ''}{${body.content}}` : body.content);
        ctx.macros[name] = { nargs, body: expansion };
        ctx.katexMacros['\\' + name] = expansion;
        if (kind !== 'DeclareMathOperator') ctx.tikzPreamble.push({ text: stripMarks(s.slice(m.index, i)), macro: name });
      }
      out += s.slice(last, m.index);
      last = i;
      re.lastIndex = i;
    }
    return out + s.slice(last);
  }

  function renderMath(ctx, tex, display) {
    const K = window.katex;
    if (!K) return '<code>' + esc(tex) + '</code>';
    try {
      // KaTeX writes every formula twice: the visual HTML and a hidden MathML
      // copy for screen readers. The MathML costs about three quarters of the
      // layout time of a maths-heavy post, so it is dropped and the source is
      // handed to assistive tech as a label instead.
      const html = K.renderToString(tex, {
        displayMode: display, throwOnError: false, macros: ctx.katexMacros, output: 'html',
      });
      const label = esc(tex.replace(/\s+/g, ' ').trim());
      return html.replace('<span class="katex">',
        `<span class="katex" role="math" aria-label="${label}">`);
    } catch (e) {
      return '<code>' + esc(tex) + '</code>';
    }
  }

  // Split an alignment body into its rows: "\\\\" at the top level only, so a
  // nested matrix or cases keeps its own row breaks.
  function splitRows(body) {
    const rows = [];
    let depth = 0, start = 0;
    for (let i = 0; i < body.length; i++) {
      if (body[i] !== '\\') continue;
      if (/^\\begin\b/.test(body.slice(i))) { depth++; i += 5; continue; }
      if (/^\\end\b/.test(body.slice(i))) { depth = Math.max(0, depth - 1); i += 3; continue; }
      if (body[i + 1] === '\\') {
        if (!depth) { rows.push(body.slice(start, i)); start = i + 2; }
        i++;
      } else i++;                                  // skip the escaped character
    }
    rows.push(body.slice(start));
    return rows;
  }

  function extractMath(ctx, s) {
    // Numbered display environments: record \label → equation number.
    const envRe = new RegExp('\\\\begin\\{(' + MATH_ENVS.map(e => e.replace('*', '\\*')).join('|') + ')\\}([\\s\\S]*?)\\\\end\\{\\1\\}', 'g');
    s = s.replace(envRe, (m, env, body) => {
      body = stripMarks(body);
      const numbered = !env.endsWith('*') && env !== 'displaymath' && env !== 'math';
      const rows = /^(multline|equation)$/.test(env) ? [body] : splitRows(body);
      let anchors = '';
      const numbers = rows.map(row => {
        const isNumbered = numbered && row.trim() && !/\\(nonumber|notag)\b/.test(row);
        if (!isNumbered) return null;
        ctx.counters.equation++;
        const lbl = /\\label\{([^}]*)\}/.exec(row);
        if (lbl) {
          const key = lbl[1].trim();
          ctx.labels[key] = { num: String(ctx.counters.equation), type: 'equation' };
          anchors += `<span class="latex-anchor" id="${esc(ctx.uid + '-' + key)}"></span>`;
        }
        return ctx.counters.equation;
      });
      // Show the number the way LaTeX does; KaTeX takes \tag per row.
      body = rows.map((row, i) => (numbers[i] && !/\\tag\b/.test(row) ? `${row}\\tag{${numbers[i]}}` : row))
        .join('\\\\');
      body = body.replace(/\\label\{[^}]*\}/g, '');
      let tex;
      if (env === 'math') return slot(ctx, renderMath(ctx, body, false), false);
      if (env === 'displaymath') tex = body;
      else if (env.startsWith('eqnarray')) tex = `\\begin{array}{rcl}${body}\\end{array}`;
      else tex = `\\begin{${env}}${body}\\end{${env}}`;
      return slot(ctx, anchors + renderMath(ctx, tex, true), false);
    });

    // \[..\], \(..\), $$..$$, $..$ — scanned so that \$ is left alone.
    let out = '';
    for (let i = 0; i < s.length; i++) {
      const c = s[i];
      if (c === '\\' && (s[i + 1] === '[' || s[i + 1] === '(')) {
        const close = s[i + 1] === '[' ? '\\]' : '\\)';
        const j = s.indexOf(close, i + 2);
        if (j >= 0) {
          const tex = stripMarks(s.slice(i + 2, j)).replace(/\\label\{[^}]*\}/g, '');
          out += slot(ctx, renderMath(ctx, tex, s[i + 1] === '['), false);
          i = j + 1;
          continue;
        }
      }
      if (c === '\\') { out += c + (s[i + 1] || ''); i++; continue; }
      if (c === '$') {
        const display = s[i + 1] === '$';
        const open = display ? 2 : 1;
        let j = i + open;
        while (j < s.length) {
          if (s[j] === '\\') { j += 2; continue; }
          if (s[j] === '$' && (!display || s[j + 1] === '$')) break;
          j++;
        }
        if (j < s.length) {
          out += slot(ctx, renderMath(ctx, stripMarks(s.slice(i + open, j)), display), false);
          i = j + open - 1;
          continue;
        }
      }
      out += c;
    }
    return out;
  }

  // ── Block level ──

  const BLOCK_RE = /\\begin\{([^}]+)\}|\\(part|chapter|section|subsection|subsubsection|paragraph|subparagraph)(\*?)|\n[ \t]*\n|\\par\b|\\(?:hrule|noindent|maketitle|tableofcontents|newpage|clearpage)\b|\\rule\s*(?:\[[^\]]*\])?\s*\{[^}]*\}\s*\{[^}]*\}/g;

  const LAYOUT_GLUE = /\\(?:hfill|hfil|quad|qquad|centering|par|medskip|bigskip|smallskip|vfill|noindent)(?![a-zA-Z])|\\[hv]space\*?\s*\{[^}]*\}|~|\\\\/g;

  function renderBlocks(ctx, s) {
    let out = '', para = '';
    const flush = () => {
      const text = para.trim();
      para = '';
      if (!text) return;
      // A paragraph made only of block-level slots is emitted bare.
      // Layout glue between them (\hfill, \quad, ...) is dropped, as on paper.
      const glueless = text.replace(LAYOUT_GLUE, '');
      const bare = stripMarks(glueless).trim();
      const onlySlots = /^(\u0001\d+\u0001\s*)+$/.test(bare) &&
        bare.match(/\u0001(\d+)\u0001/g).every(t => ctx.slots[+t.slice(1, -1)].block);
      if (onlySlots) { out += glueless.replace(MARK_RE, (x, n) => lineAnchor(n)).trim(); return; }
      const first = /^\s*\u0005(\d+)\u0005/.exec(text);
      const html = renderInline(ctx, first ? text.slice(first[0].length) : text).trim();
      if (html.replace(/<(?!img|hr|br|\u0001)[^>]*>/g, '').trim()) {
        out += (first ? `<p data-line="${first[1]}">` : '<p>') + html + '</p>';
      }
    };

    // The marker of the line a block starts on tags that block's element.
    const takeLine = () => {
      const t = /\u0005(\d+)\u0005[ \t]*$/.exec(para);
      if (!t) return null;
      para = para.slice(0, t.index);
      return t[1];
    };
    const tagLine = (html, line) => line ? html.replace(/^<([a-zA-Z][\w-]*)/, `<$1 data-line="${line}"`) : html;

    const re = new RegExp(BLOCK_RE.source, 'g');
    let last = 0, m;
    while ((m = re.exec(s))) {
      para += s.slice(last, m.index);
      last = re.lastIndex;
      const tok = m[0];
      const line = /^\\/.test(tok) ? takeLine() : null;
      if (m[1]) {
        const env = m[1].trim();
        const { bodyEnd, end } = findEnd(s, env, re.lastIndex);
        const body = s.slice(re.lastIndex, bodyEnd);
        flush();
        out += tagLine(renderEnvironment(ctx, env, body), line);
        last = end;
        re.lastIndex = end;
      } else if (m[2]) {
        let i = re.lastIndex;
        const short = readOptional(s, i); if (short) i = short.end;
        const title = readGroup(s, i);
        if (!title) continue;
        last = re.lastIndex = title.end;
        if (m[2] === 'paragraph' || m[2] === 'subparagraph') {
          if (line) para += `\u0005${line}\u0005`;
          para += slot(ctx, '<strong class="latex-paragraph">' + renderInline(ctx, title.content) + '</strong> ', false);
          continue;
        }
        flush();
        out += tagLine(renderHeading(ctx, m[2], !!m[3], title.content, s.slice(last)), line);
      } else if (/^\\(hrule|rule)/.test(tok)) {
        flush();
        out += tagLine('<hr class="latex-rule">', line);
      } else if (/^\n|^\\par/.test(tok)) {
        flush();
      }
      // \noindent, \maketitle, ... are dropped (their line marker stays with the text).
      else if (line) para += `\u0005${line}\u0005`;
    }
    para += s.slice(last);
    flush();
    return out;
  }

  function renderHeading(ctx, kind, starred, title, rest) {
    const level = { part: 2, chapter: 2, section: 2, subsection: 3, subsubsection: 4 }[kind];
    let num = '';
    if (!starred && /section$/.test(kind)) {
      const c = ctx.counters;
      if (kind === 'section') { c.section++; c.subsection = 0; c.subsubsection = 0; num = `${c.section}`; }
      if (kind === 'subsection') { c.subsection++; c.subsubsection = 0; num = `${c.section}.${c.subsection}`; }
      if (kind === 'subsubsection') { c.subsubsection++; num = `${c.section}.${c.subsection}.${c.subsubsection}`; }
    }
    // A \label right after the heading names it.
    const lbl = /^\s*\\label\{([^}]*)\}/.exec(rest);
    const id = lbl ? `${ctx.uid}-${lbl[1].trim()}` : '';
    // The heading carries the id itself, so the same \label must not also
    // render its own anchor further down — that would be a duplicate id.
    if (lbl) (ctx.headingLabels || (ctx.headingLabels = new Set())).add(lbl[1].trim());
    if (lbl && num) ctx.labels[lbl[1].trim()] = { num, type: 'section' };
    ctx.currentRef = num ? { num, type: 'section' } : null;
    return `<h${level}${id ? ` id="${esc(id)}"` : ''}>` +
      (num ? `<span class="latex-secnum">${num}</span>` : '') +
      renderInline(ctx, title) + `</h${level}>`;
  }

  function renderEnvironment(ctx, env, body) {
    const base = env.replace(/\*$/, '');
    if (LIST_ENVS[env]) return renderList(ctx, env, body);
    if (TABULAR_ENVS.includes(env)) return renderTabular(ctx, env, body, null);
    if (FLOAT_ENVS[env]) return renderFloat(ctx, FLOAT_ENVS[env], env, body);
    if (env === 'subfigure' || env === 'subtable') {
      return renderSubfloat(ctx, env === 'subtable' ? 'table' : 'figure', String(ctx.counters.figure + 1), body);
    }
    if (QUOTE_ENVS.includes(env)) return '<blockquote class="latex-quote">' + renderBlocks(ctx, body) + '</blockquote>';
    if (env === 'center') return '<div class="latex-center">' + renderBlocks(ctx, body) + '</div>';
    if (env === 'flushright') return '<div class="latex-right">' + renderBlocks(ctx, body) + '</div>';
    if (env === 'flushleft') return '<div>' + renderBlocks(ctx, body) + '</div>';
    if (env === 'abstract') {
      return '<div class="latex-abstract"><p class="latex-abstract-title">' + ctx.names.abstract + '</p>' +
        renderBlocks(ctx, body) + '</div>';
    }
    if (env === 'thebibliography') return renderBibliography(ctx, body);
    if (env === 'algorithmic' || env === 'algorithmic*') {
      const opt = readOptional(body, 0);
      return renderAlgorithmic(ctx, opt ? body.slice(opt.end) : body, !!opt);
    }
    if (env === 'adjustbox') {
      const g = readGroup(body, 0);
      return '<div class="latex-fit"><div>' + renderBlocks(ctx, g ? body.slice(g.end) : body) + '</div></div>';
    }
    if (env === 'latexfit') return '<div class="latex-fit"><div>' + renderBlocks(ctx, body) + '</div></div>';
    if (env === 'minipage') {
      const opt = readOptional(body, 0);
      const w = readGroup(body, opt ? opt.end : 0);
      const width = w ? cssWidth(w.content) : '';
      return `<div class="latex-minipage"${width ? ` style="width:${width}"` : ''}>` +
        renderBlocks(ctx, w ? body.slice(w.end) : body) + '</div>';
    }
    if (ctx.theorems[env] || ctx.theorems[base]) return renderTheorem(ctx, ctx.theorems[env] || ctx.theorems[base], env, body);
    // document, unknown environments, ...: just their content.
    return renderBlocks(ctx, body);
  }

  function renderList(ctx, env, body) {
    const tag = LIST_ENVS[env];
    const chunks = splitTopLevel(body, (s, k) => {
      if (!s.startsWith('\\item', k) || /[a-zA-Z]/.test(s[k + 5] || '')) return 0;
      return 5;
    });
    // The line marker in front of each \item trails the previous chunk.
    const lines = [];
    for (let k = 0; k < chunks.length - 1; k++) {
      const t = /\u0005(\d+)\u0005[ \t]*$/.exec(chunks[k]);
      lines.push(t ? t[1] : null);
      if (t) chunks[k] = chunks[k].slice(0, t.index);
    }
    const items = chunks.slice(1);
    ctx.listDepth++;
    const types = ['1', 'a', 'i', 'A'];
    const inner = items.map((raw, n) => {
      const dl = lines[n] ? ` data-line="${lines[n]}"` : '';
      let label = null;
      const opt = readOptional(raw, 0);
      if (opt) { label = opt.content; raw = raw.slice(opt.end); }
      let html = renderBlocks(ctx, raw);
      // A single paragraph stays tight inside its list item.
      if (/^<p[ >][\s\S]*<\/p>$/.test(html) && html.indexOf('<p', 1) < 0) html = html.replace(/^<p[^>]*>/, '').slice(0, -4);
      if (tag === 'dl') return `<dt${dl}>${label != null ? renderInline(ctx, label) : ''}</dt><dd>${html}</dd>`;
      if (label != null) return `<li${dl} class="latex-custom-label"><span class="latex-item-label">${renderInline(ctx, label)}</span>${html}</li>`;
      return `<li${dl}>${html}</li>`;
    }).join('');
    ctx.listDepth--;
    const type = tag === 'ol' ? ` type="${types[ctx.listDepth % 4]}"` : '';
    return `<${tag} class="latex-list"${type}>${inner}</${tag}>`;
  }

  const SUBFLOAT_ENVS = ['subfigure', 'subtable', 'minipage'];

  // \caption{...} → a block slot rendered in place (above or below the content).
  function replaceCaptions(ctx, body, label) {
    body = body.replace(/\\caption\*?\s*(?:\[[^\]]*\])?\s*(?=\{)/g, '\\caption');
    let out = '', i = 0, k;
    while ((k = body.indexOf('\\caption', i)) >= 0) {
      const g = readGroup(body, k + 8);
      if (!g) break;
      out += body.slice(i, k);
      // The caption's own source line goes on the <figcaption>.
      const t = /\u0005(\d+)\u0005[ \t]*$/.exec(out);
      if (t) out = out.slice(0, t.index);
      const cap = `<figcaption${t ? ` data-line="${t[1]}"` : ''}><span class="latex-cap-label">${label}</span> ` +
        renderInline(ctx, g.content) + '</figcaption>';
      out += '\n\n' + slot(ctx, cap, true) + '\n\n';
      i = g.end;
    }
    return out + body.slice(i);
  }

  function takeLabels(ctx, body, num, type) {
    let id = '';
    body = body.replace(/\\label\{([^}]*)\}/g, (m, key) => {
      key = key.trim();
      if (num) ctx.labels[key] = { num, type };
      if (!id) id = `${ctx.uid}-${key}`;
      return '';
    });
    return { body, id };
  }

  function capLabel(ctx, kind, num) {
    return `${ctx.names[kind]} ${num}${ctx.names === NAMES.zh ? '' : ':'}`;
  }

  // Like LaTeX, a float is numbered by its own \caption; sub-figures inside it
  // are rendered first so their captions and labels stay theirs.
  function renderFloat(ctx, kind, env, body) {
    const prev = ctx.currentRef;
    if (env === 'wrapfigure') {
      const o = readOptional(body, 0);
      let j = o ? o.end : 0;
      for (let a = 0; a < 2; a++) { const g = readGroup(body, j); if (g) j = g.end; }
      body = body.slice(j);
    } else {
      const o = readOptional(body, 0); // placement like [htbp]
      if (o && /^[!htbpH]*$/.test(o.content.trim())) body = body.slice(o.end);
    }

    // Mask nested sub-floats so the top-level caption check sees only ours.
    const nested = [];
    let top = '', i = 0;
    const openRe = new RegExp('\\\\begin\\{(' + SUBFLOAT_ENVS.join('|') + ')\\}', 'g');
    let m;
    while ((m = openRe.exec(body))) {
      const { bodyEnd, end } = findEnd(body, m[1], m.index + m[0].length);
      top += body.slice(i, m.index) + `\u0003${nested.length}\u0003`;
      nested.push({ env: m[1], body: body.slice(m.index + m[0].length, bodyEnd) });
      i = end;
      openRe.lastIndex = end;
    }
    top += body.slice(i);

    const hasCaption = /\\caption/.test(top);
    const n = hasCaption ? String(++ctx.counters[kind]) : null;
    ctx.currentRef = n ? { num: n, type: kind } : prev;
    ctx.subCounter = 0;

    top = top.replace(/\u0003(\d+)\u0003/g, (x, idx) => {
      const { env: e, body: b } = nested[+idx];
      if (e === 'minipage' && !/\\caption/.test(b)) return slot(ctx, renderEnvironment(ctx, e, b), true);
      if (e === 'minipage') return slot(ctx, renderMinipageFloat(ctx, kind, b), true);
      return slot(ctx, renderSubfloat(ctx, e === 'subtable' ? 'table' : kind, n || String(ctx.counters[kind] + 1), b), true);
    });

    if (n) top = replaceCaptions(ctx, top, capLabel(ctx, kind, n));
    const lab = takeLabels(ctx, top, n, kind);
    const html = renderBlocks(ctx, lab.body);
    ctx.currentRef = prev;
    return `<figure class="latex-float latex-float-${kind}"${lab.id ? ` id="${esc(lab.id)}"` : ''}>${html}</figure>`;
  }

  // A captioned minipage inside a float is a float of its own (side-by-side figures).
  function renderMinipageFloat(ctx, kind, body) {
    const o = readOptional(body, 0);
    const w = readGroup(body, o ? o.end : 0);
    const width = w ? cssWidth(w.content) : '';
    const inner = renderFloat(ctx, kind, 'minipage', w ? body.slice(w.end) : body);
    return inner.replace('<figure class="latex-float', `<figure${width ? ` style="width:${width}"` : ''} class="latex-subfloat latex-float`);
  }

  // subfigure / subtable: "(a) caption", referenced as "1a".
  function renderSubfloat(ctx, kind, parentNum, body) {
    const o = readOptional(body, 0);
    const w = readGroup(body, o ? o.end : 0);
    const width = w ? cssWidth(w.content) : '';
    body = w ? body.slice(w.end) : body;
    const letter = String.fromCharCode(97 + (ctx.subCounter++ % 26));
    const prev = ctx.currentRef;
    ctx.currentRef = { num: parentNum + letter, type: kind };
    body = replaceCaptions(ctx, body, `(${letter})`);
    const lab = takeLabels(ctx, body, parentNum + letter, kind);
    const html = renderBlocks(ctx, lab.body);
    ctx.currentRef = prev;
    return `<figure class="latex-subfloat"${width ? ` style="width:${width}"` : ''}${lab.id ? ` id="${esc(lab.id)}"` : ''}>${html}</figure>`;
  }

  // "0.45\linewidth" → "45%", "5cm" → "5cm"
  function cssWidth(w) {
    const rel = /^\s*([\d.]*)\s*\\(linewidth|textwidth|columnwidth|hsize)/.exec(w);
    if (rel) return Math.round(parseFloat(rel[1] || '1') * 1000) / 10 + '%';
    const abs = /^\s*([\d.]+)\s*(cm|mm|in|pt|em|px)\s*$/.exec(w);
    return abs ? abs[1] + abs[2] : '';
  }

  // algorithmicx / algpseudocode: \State, \If{…}, \For{…}, \Function{…}{…} …
  // Rendered as indented, optionally numbered lines with bold keywords.
  const ALG_OPEN = {
    If: ['if', 'then', 1], ElsIf: ['else if', 'then', 0], For: ['for', 'do', 1],
    ForAll: ['for all', 'do', 1], While: ['while', 'do', 1], Until: ['until', '', -1],
    Function: ['function', '', 1], Procedure: ['procedure', '', 1],
  };
  const ALG_PLAIN = {
    Else: ['else', 0], Loop: ['loop', 1], Repeat: ['repeat', 1],
    EndIf: ['end if', -1], EndFor: ['end for', -1], EndWhile: ['end while', -1],
    EndLoop: ['end loop', -1], EndFunction: ['end function', -1], EndProcedure: ['end procedure', -1],
  };
  const ALG_LABELLED = {
    Require: 'Require', Ensure: 'Ensure', Input: 'Input', Output: 'Output', Initialize: 'Initialize',
  };

  function renderAlgorithmic(ctx, body, numbered) {
    const kw = (t) => `<span class="latex-alg-kw">${t}</span>`;
    const lines = [];
    let indent = 0, i = 0;
    const push = (html, opts = {}) => lines.push({ indent: Math.max(0, indent), html, numbered: opts.plain !== true });

    while (i < body.length) {
      const m = /^\\([A-Za-z]+)\*?/.exec(body.slice(i));
      if (!m) { i++; continue; }
      const name = m[1];
      i += m[0].length;
      const arg = () => { const g = readGroup(body, i); if (g) { i = g.end; return renderInline(ctx, g.content); } return ''; };
      const rest = () => {
        // text up to the next algorithmic command on its own
        const next = /\\(State|Statex|If|ElsIf|Else|EndIf|For|ForAll|EndFor|While|EndWhile|Repeat|Until|Loop|EndLoop|Function|EndFunction|Procedure|EndProcedure|Require|Ensure|Input|Output|Initialize|Return|Comment)\b/.exec(body.slice(i));
        const chunk = body.slice(i, next ? i + next.index : body.length);
        i = next ? i + next.index : body.length;
        return renderInline(ctx, chunk.trim());
      };
      if (name === 'State' || name === 'Statex') {
        // "\State \Return x" is one line, so an empty \State adds nothing.
        const text = rest();
        if (text) push(text, { plain: name === 'Statex' });
      } else if (ALG_LABELLED[name]) {
        push(`${kw(ALG_LABELLED[name] + ':')} ${rest()}`, { plain: true });
      } else if (ALG_OPEN[name]) {
        const [open, close, delta] = ALG_OPEN[name];
        // \ElsIf and \Until sit one level out, like \Else.
        if (delta < 0 || name === 'ElsIf') indent -= 1;
        if (name === 'Function' || name === 'Procedure') {
          const fn = arg(), args = arg();
          push(`${kw(open)} ${fn}(${args})`);
        } else {
          const cond = arg();
          push(`${kw(open)} ${cond}${close ? ' ' + kw(close) : ''}${rest()}`);
        }
        if (name === 'ElsIf') indent += 1;
        if (delta > 0) indent += delta;
      } else if (ALG_PLAIN[name]) {
        const [text, delta] = ALG_PLAIN[name];
        if (delta < 0) indent += delta;
        if (name === 'Else') { indent -= 1; push(kw(text)); indent += 1; }
        else push(kw(text) + rest());
        if (delta > 0) indent += delta;
      } else if (name === 'Return') {
        push(`${kw('return')} ${rest()}`);
      } else if (name === 'Comment') {
        const c = arg();
        const last = lines[lines.length - 1];
        const note = `<span class="latex-alg-comment">▷ ${c}</span>`;
        if (last) last.html += ' ' + note; else push(note);
      } else if (name === 'Call') {
        const fn = arg(), args = arg();
        const last = lines[lines.length - 1];
        const call = `${fn}(${args})`;
        if (last) last.html += call; else push(call);
      } else if (name === 'algstore' || name === 'algrestore' || name === 'algsetup') {
        readGroup(body, i);
      }
    }

    const items = lines.map((l, n) =>
      `<div class="latex-alg-line" style="padding-left:${l.indent * 1.4}em">` +
      (numbered ? `<span class="latex-alg-num">${l.numbered ? lines.slice(0, n + 1).filter(x => x.numbered).length : ''}</span>` : '') +
      `<span>${l.html}</span></div>`).join('');
    return `<div class="latex-alg${numbered ? ' numbered' : ''}">${items}</div>`;
  }

  function renderBibliography(ctx, body) {
    const w = readGroup(body, 0); // widest-label argument
    const items = splitTopLevel(w ? body.slice(w.end) : body, (s, k) =>
      s.startsWith('\\bibitem', k) && !/[a-zA-Z]/.test(s[k + 8] || '') ? 8 : 0);
    // As with \item: the marker before each \bibitem trails the previous chunk.
    const lines = items.map((c, k) => {
      const t = /\u0005(\d+)\u0005[ \t]*$/.exec(c);
      if (t) items[k] = c.slice(0, t.index);
      return t && t[1];
    });
    const lis = items.slice(1).map((raw, n) => {
      const o = readOptional(raw, 0);
      const key = readGroup(raw, o ? o.end : 0);
      if (!key) return '';
      const k = key.content.trim();
      const num = ctx.bibAY[k] ? '' : `<span class="latex-bib-num">[${ctx.bib[k]}]</span>`;
      return `<li id="${esc(ctx.uid + '-bib-' + k)}"${lines[n] ? ` data-line="${lines[n]}"` : ''}>${num}` +
        renderInline(ctx, raw.slice(key.end).trim()) + '</li>';
    }).join('');
    const ay = Object.keys(ctx.bibAY).length === Object.keys(ctx.bib).length && Object.keys(ctx.bib).length > 0;
    return `<div class="latex-bib${ay ? ' latex-bib-ay' : ''}"><h2>${ctx.names.references}</h2><ol>${lis}</ol></div>`;
  }

  function renderTheorem(ctx, def, env, body) {
    const key = env.replace(/\*$/, '');
    const title = def.title || ctx.names[def.name || key] || key;
    let num = '';
    if (def.counter && !env.endsWith('*')) {
      ctx.counters['thm-' + def.counter] = (ctx.counters['thm-' + def.counter] || 0) + 1;
      num = String(ctx.counters['thm-' + def.counter]);
    }
    let note = '';
    const opt = readOptional(body, 0);
    if (opt) { note = opt.content; body = body.slice(opt.end); }
    let id = '';
    body = body.replace(/\\label\{([^}]*)\}/, (m, k) => {
      k = k.trim();
      if (num) ctx.labels[k] = { num, type: key };
      id = `${ctx.uid}-${k}`;
      return '';
    });
    const isProof = key === 'proof';
    const head = `<span class="latex-thm-head">${esc(title)}${num ? ' ' + num : ''}` +
      (note ? ` <span class="latex-thm-note">(${renderInline(ctx, note)})</span>` : '') +
      (isProof ? '.' : (ctx.names === NAMES.zh ? '' : '.')) + '</span> ';
    let html = renderBlocks(ctx, body);
    if (/^<p[ >]/.test(html)) html = html.replace(/^(<p[^>]*>)/, '$1' + head);
    else html = '<p>' + head + '</p>' + html;
    if (isProof) {
      const qed = '<span class="latex-qed">∎</span>';
      html = html.endsWith('</p>') ? html.slice(0, -4) + qed + '</p>' : html + qed;
    }
    return `<div class="latex-theorem latex-${isProof ? 'proof' : 'thm'}"${id ? ` id="${esc(id)}"` : ''}>${html}</div>`;
  }

  // ── Tables ──

  function parseColumnSpec(spec) {
    const cols = [];
    let pendingLeftRule = false;
    for (let i = 0; i < spec.length; i++) {
      const c = spec[i];
      if (c === '|') {
        if (cols.length && !pendingLeftRule) cols[cols.length - 1].right = true;
        else pendingLeftRule = true;
        if (!cols.length) pendingLeftRule = true;
        continue;
      }
      if (c === '@' || c === '!' || c === '>' || c === '<') {
        const g = readGroup(spec, i + 1); if (g) i = g.end - 1;
        continue;
      }
      if (c === '*') {
        const n = readGroup(spec, i + 1); if (!n) continue;
        const sub = readGroup(spec, n.end); if (!sub) continue;
        const copies = Math.max(0, parseInt(n.content, 10) || 0);
        if (copies * sub.content.length > 4096) throw new RangeError('Column specification too large');
        const rep = sub.content.repeat(copies);
        spec = spec.slice(0, i) + rep + spec.slice(sub.end);
        i--;
        continue;
      }
      let align = null;
      if (c === 'l' || c === 'L') align = 'left';
      else if (c === 'c' || c === 'C') align = 'center';
      else if (c === 'r' || c === 'R' || c === 'S') align = 'right';
      else if (c === 'p' || c === 'm' || c === 'b') {
        align = 'left';
        const g = readGroup(spec, i + 1); if (g) i = g.end - 1;
      } else if (c === 'X' || c === 'J') align = 'left';
      if (align) {
        cols.push({ align, left: pendingLeftRule, right: false });
        pendingLeftRule = false;
      }
    }
    return cols;
  }

  const RULE_RE = /^\s*\\(hline|toprule|midrule|bottomrule|cline|cmidrule|specialrule|addlinespace|morecmidrules|endhead|endfirsthead|endfoot|endlastfoot)\b/;

  function renderTabular(ctx, env, body, captionHtml) {
    let i = 0;
    if (env.startsWith('tabular*') || env === 'tabularx' || env === 'tabulary') {
      const w = readGroup(body, i); if (w) i = w.end;
    }
    const pos = readOptional(body, i); if (pos) i = pos.end;
    const specG = readGroup(body, i);
    const cols = parseColumnSpec(specG ? specG.content : '');
    body = specG ? body.slice(specG.end) : body.slice(i);

    // longtable may carry its own caption.
    body = body.replace(/\\caption\*?\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}\s*(\\\\)?/, (m, cap) => {
      const n = ++ctx.counters.table;
      captionHtml = `<figcaption><span class="latex-cap-label">${ctx.names.table} ${n}${ctx.names === NAMES.zh ? '' : ':'}</span> ${renderInline(ctx, cap)}</figcaption>`;
      return '';
    });

    const rawRows = splitTopLevel(body, (s, k) => {
      if (s.startsWith('\\\\', k)) {
        const opt = /^\\\\\*?\s*(\[[^\]]*\])?/.exec(s.slice(k));
        return opt[0].length;
      }
      if (s.startsWith('\\tabularnewline', k)) return 15;
      return 0;
    });

    const rows = [];
    let pending = [];
    rawRows.forEach(raw => {
      const lm = /\u0005(\d+)\u0005/.exec(raw);
      let rest = stripMarks(raw);
      let m;
      while ((m = RULE_RE.exec(rest))) {
        let j = m[0].length;
        const kind = m[1];
        let trim = '';
        if (kind === 'cmidrule') {
          const t = /^\s*\(([^)]*)\)/.exec(rest.slice(j));
          if (t) { j += t[0].length; trim = t[1]; }
        }
        let range = null;
        if (kind === 'cline' || kind === 'cmidrule') {
          const g = readGroup(rest, j);
          if (g) { j = g.end; const r = /(\d+)\s*-\s*(\d+)/.exec(g.content); if (r) range = [+r[1], +r[2]]; }
        }
        if (kind === 'specialrule') { for (let a = 0; a < 3; a++) { const g = readGroup(rest, j); if (g) j = g.end; } }
        if (kind === 'addlinespace') { const o = readOptional(rest, j); if (o) j = o.end; }
        if (!/^(addlinespace|endhead|endfirsthead|endfoot|endlastfoot|morecmidrules)$/.test(kind)) pending.push({ kind, range, trim });
        rest = rest.slice(j);
      }
      // \rowcolor must open the row.
      let bg = null;
      const rc = /^\s*\\rowcolor\s*(?:\[([^\]]*)\])?\s*\{([^}]*)\}/.exec(rest);
      if (rc) { bg = safeColor(rc[2], rc[1]); rest = rest.slice(rc[0].length); }
      if (rest.trim()) {
        rows.push({ cells: splitTopLevel(rest, (s, k) => (s[k] === '&' ? 1 : 0)), rules: pending, bg, line: lm && lm[1] });
        pending = [];
      }
    });
    const bottomRules = pending;

    // Header rows: everything before the first \midrule, or the first row
    // when the table opens with a rule and has one right after row 1.
    let headerCount = 0;
    const mid = rows.findIndex((r, k) => k > 0 && r.rules.some(x => x.kind === 'midrule'));
    if (mid > 0) headerCount = mid;
    else if (rows.length > 1 && rows[0].rules.length && rows[1].rules.some(x => x.kind === 'hline' || x.kind === 'midrule')) headerCount = 1;

    const rowspanLeft = [];
    const trHtml = rows.map((row, r) => {
      const isHead = r < headerCount;
      const tag = isHead ? 'th' : 'td';
      const topClass = ruleClass(row.rules);
      const partial = row.rules.filter(x => x.range);
      let col = 0;
      const cells = [];
      row.cells.forEach(raw => {
        while (rowspanLeft[col] > 0 && !raw.trim()) { rowspanLeft[col]--; col++; return; }
        let span = 1, rowspan = 1, align = cols[col] ? cols[col].align : 'left', content = raw.trim();
        let colSpec = cols[col];
        const mc = /^\\multicolumn\s*\{(\d+)\}\s*/.exec(content);
        if (mc) {
          span = +mc[1];
          const spec = readGroup(content, mc[0].length);
          const inner = spec && readGroup(content, spec.end);
          if (spec) {
            const c = parseColumnSpec(spec.content)[0];
            if (c) { align = c.align; colSpec = { ...c, left: c.left, right: spec.content.trim().endsWith('|') }; }
          }
          content = inner ? inner.content : '';
        }
        const mr = /^\\multirow\s*(?:\[[^\]]*\])?\s*\{(\d+)\}\s*/.exec(content);
        if (mr) {
          rowspan = +mr[1];
          const w = readGroup(content, mr[0].length);
          const inner = w && readGroup(content, w.end);
          content = inner ? inner.content : '';
          for (let k = 0; k < span; k++) rowspanLeft[col + k] = rowspan - 1;
        }
        let cellBg = null;
        content = content.replace(/\\cellcolor\s*(?:\[([^\]]*)\])?\s*\{([^}]*)\}/, (m, model, c) => {
          cellBg = safeColor(c, model);
          return '';
        }).trim();
        const cls = [];
        if (colSpec && colSpec.left) cls.push('vl');
        const lastCol = cols[col + span - 1];
        if ((mc ? colSpec && colSpec.right : lastCol && lastCol.right)) cls.push('vr');
        // \cmidrule(lr) is trimmed only at the ends of its range.
        const cl = partial.find(p => col + 1 <= p.range[1] && col + span >= p.range[0]);
        if (cl) {
          cls.push('cline');
          if (cl.trim && cl.trim.includes('l') && col + 1 <= cl.range[0]) cls.push('cl-l');
          if (cl.trim && cl.trim.includes('r') && col + span >= cl.range[1]) cls.push('cl-r');
        }
        if (align !== 'left') cls.push('a-' + align);
        cells.push(`<${tag}${span > 1 ? ` colspan="${span}"` : ''}${rowspan > 1 ? ` rowspan="${rowspan}"` : ''}` +
          `${cls.length ? ` class="${cls.join(' ')}"` : ''}${cellBg ? ` style="background-color:${cellBg}"` : ''}>` +
          `${renderInline(ctx, content)}</${tag}>`);
        col += span;
      });
      // class stays first: the bottom-rule pass below merges into it.
      return `<tr${topClass ? ` class="${topClass}"` : ''}${row.line ? ` data-line="${row.line}"` : ''}${row.bg ? ` style="background-color:${row.bg}"` : ''}>${cells.join('')}</tr>`;
    });

    const bottom = ruleClass(bottomRules).replace(/rule-top/g, 'rule-bottom');
    const head = trHtml.slice(0, headerCount).join('');
    const bodyRows = trHtml.slice(headerCount);
    if (bottom && bodyRows.length) bodyRows[bodyRows.length - 1] = bodyRows[bodyRows.length - 1].replace(/^<tr( class="([^"]*)")?/, (m, a, c) => `<tr class="${c ? c + ' ' : ''}${bottom}"`);
    const table = '<div class="latex-table-wrap"><table class="latex-table">' +
      (head ? '<thead>' + head + '</thead>' : '') + '<tbody>' + bodyRows.join('') + '</tbody></table></div>';
    return captionHtml ? `<figure class="latex-float latex-table-float">${captionHtml}${table}</figure>` : table;
  }

  function ruleClass(rules) {
    const full = rules.filter(x => !x.range);
    if (!full.length) return '';
    const heavy = full.some(x => x.kind === 'toprule' || x.kind === 'bottomrule' || x.kind === 'specialrule');
    const double = full.length > 1;
    return 'rule-top' + (heavy ? ' rule-heavy' : '') + (double ? ' rule-double' : '');
  }

  // ── Inline ──

  function renderInline(ctx, s) {
    let out = '';
    for (let i = 0; i < s.length; i++) {
      const c = s[i];
      if (c === '\u0005') {
        const j = s.indexOf('\u0005', i + 1);
        out += lineAnchor(s.slice(i + 1, j));
        i = j;
        continue;
      }
      if (c === SLOT) {
        const j = s.indexOf(SLOT, i + 1);
        out += s.slice(i, j + 1);
        i = j;
        continue;
      }
      if (c === '\\') {
        const r = renderCommand(ctx, s, i);
        if (r.rest != null) return out + r.html + renderInline(ctx, r.rest) + r.close;
        out += r.html;
        i = r.end - 1;
        continue;
      }
      if (c === '{') {
        const g = readGroup(s, i);
        out += renderInline(ctx, g.content);
        i = g.end - 1;
        continue;
      }
      if (c === '}') continue;
      if (c === '~') { out += '&nbsp;'; continue; }
      if (c === '-' && s[i + 1] === '-') {
        if (s[i + 2] === '-') { out += '—'; i += 2; } else { out += '–'; i += 1; }
        continue;
      }
      if (c === '`') { if (s[i + 1] === '`') { out += '“'; i++; } else out += '‘'; continue; }
      if (c === "'") { if (s[i + 1] === "'") { out += '”'; i++; } else out += '’'; continue; }
      if (c === '\n') { out += ' '; continue; }
      if (c === '&') { out += '&amp;'; continue; }
      if (c === '<') { out += '&lt;'; continue; }
      if (c === '>') { out += '&gt;'; continue; }
      if (c === '"') { out += '&quot;'; continue; }
      out += c;
    }
    return out;
  }

  // Returns { html, end } or, for declarations like \bfseries that affect
  // the rest of the group, { html, rest, close }.
  function renderCommand(ctx, s, i) {
    const m = /^\\([a-zA-Z]+\*?|.)/.exec(s.slice(i));
    if (!m) return { html: '\\', end: i + 1 };
    const name = m[1];
    let end = i + m[0].length;

    // Control symbols.
    if (name.length === 1 && !/[a-zA-Z]/.test(name)) {
      if (name === '\\') {
        const opt = /^\*?\s*\[[^\]]*\]/.exec(s.slice(end));
        return { html: '<br>', end: end + (opt ? opt[0].length : 0) };
      }
      if (ACCENTS[name]) {
        const a = readArg(s, end);
        return { html: esc((a.content + ACCENTS[name]).normalize('NFC')), end: a.end };
      }
      const map = { ',': '&thinsp;', ';': '&ensp;', ':': '&ensp;', '!': '', ' ': ' ', '\n': ' ', '-': '', '/': '', '@': '', '&': '&amp;', '%': '%', '$': '$', '#': '#', '_': '_', '{': '{', '}': '}' };
      return { html: map[name] != null ? map[name] : esc(name), end };
    }

    // Letter accents like \c{c}, \v{s}.
    if (ACCENTS[name] && name.length === 1) {
      const a = readArg(s, end);
      return { html: esc((a.content + ACCENTS[name]).normalize('NFC')), end: a.end };
    }

    if (DECLARATIONS[name]) {
      const [open, close] = DECLARATIONS[name];
      return { html: open, rest: s.slice(end), close };
    }
    if (SIZES[name] != null) {
      return { html: `<span style="font-size:${SIZES[name]}em">`, rest: s.slice(end), close: '</span>' };
    }
    if (name === 'color') {
      const g = readGroup(s, end);
      if (g) return { html: `<span style="color:${safeColor(g.content)}">`, rest: s.slice(g.end), close: '</span>' };
    }

    if (WRAPPERS[name]) {
      const a = readArg(s, end);
      const [open, close] = WRAPPERS[name];
      return { html: open + renderInline(ctx, a.content) + close, end: a.end };
    }
    if (SYMBOLS[name] != null) {
      // TeX drops the spaces after a control word: "\textbackslash hline" → "\hline".
      if (/[a-zA-Z]$/.test(name)) while (s[end] === ' ' || s[end] === '\t') end++;
      return { html: SYMBOLS[name], end };
    }
    if (name === 'today') {
      return { html: esc(new Date().toLocaleDateString(ctx.names === NAMES.zh ? 'zh-CN' : 'en-US', { year: 'numeric', month: 'long', day: 'numeric' })), end };
    }

    switch (name) {
      case 'textcolor': {
        const o = readOptional(s, end); if (o) end = o.end;
        const col = readGroup(s, end); const txt = col && readArg(s, col.end);
        if (!txt) break;
        // The colour travels as a variable so the page can adapt it to a dark
        // theme without losing what the author wrote.
        return { html: `<span class="latex-color" style="--author-color:${safeColor(col.content, o && o.content)}">${renderInline(ctx, txt.content)}</span>`, end: txt.end };
      }
      case 'colorbox': {
        const col = readGroup(s, end); const txt = col && readArg(s, col.end);
        if (!txt) break;
        return { html: `<span class="latex-colorbox" style="background:${safeColor(col.content)}">${renderInline(ctx, txt.content)}</span>`, end: txt.end };
      }
      case 'href': {
        const u = readGroup(s, end); const t = u && readArg(s, u.end);
        if (!t) break;
        return { html: `<a href="${esc(safeUrl(unescapeUrl(u.content)))}">${renderInline(ctx, t.content)}</a>`, end: t.end };
      }
      case 'url': {
        const u = readGroup(s, end); if (!u) break;
        const url = unescapeUrl(u.content);
        return { html: `<a href="${esc(safeUrl(url))}" class="latex-url">${esc(url)}</a>`, end: u.end };
      }
      case 'footnote': {
        const o = readOptional(s, end); if (o) end = o.end;
        const a = readArg(s, end);
        ctx.footnotes.push(renderInline(ctx, a.content));
        const n = ctx.footnotes.length;
        return { html: `<sup class="latex-fn-ref" id="${ctx.uid}-fnref${n}"><a href="#${ctx.uid}-fn${n}">${n}</a></sup>`, end: a.end };
      }
      case 'includegraphics':
      case 'includegraphics*': {
        const o = readOptional(s, end); if (o) end = o.end;
        const p = readGroup(s, end); if (!p) break;
        return { html: imageTag(p.content.trim(), o ? o.content : ''), end: p.end };
      }
      case 'label': {
        const a = readGroup(s, end); if (!a) break;
        const key = a.content.trim();
        if (ctx.currentRef && !ctx.labels[key]) ctx.labels[key] = { ...ctx.currentRef };
        if (ctx.headingLabels && ctx.headingLabels.has(key)) return { html: '', end: a.end };
        return { html: `<span id="${esc(ctx.uid + '-' + key)}"></span>`, end: a.end };
      }
      case 'ref': case 'eqref': case 'autoref': case 'cref': case 'Cref': case 'pageref': case 'nameref': {
        const a = readGroup(s, end); if (!a) break;
        const keys = a.content.split(',').map(k => k.trim()).filter(Boolean);
        const html = keys.map(key => {
          const link = `<a class="latex-ref" href="#${esc(ctx.uid + '-' + key)}">${REF}${key}${REF}</a>`;
          if (name === 'eqref') return `(${link})`;
          if (name === 'ref' || name === 'pageref' || name === 'nameref') return link;
          return `${REF}@type:${key}${REF}${link}`;
        }).join(', ');
        return { html, end: a.end };
      }
      case 'cite': case 'citep': case 'citet': case 'parencite': case 'textcite': case 'autocite':
      case 'citealp': case 'citealt': case 'citeauthor': case 'citeyear': case 'citeyearpar':
      case 'Citet': case 'Citep': case 'Citealp': case 'Citealt': case 'Citeauthor':
      case 'cite*': case 'citep*': case 'citet*': case 'Citet*': case 'Citep*': {
        const o = readOptional(s, end); if (o) end = o.end;
        const o2 = readOptional(s, end); if (o2) end = o2.end;
        const a = readGroup(s, end); if (!a) break;
        const keys = a.content.split(',').map(k => k.trim()).filter(Boolean);
        const href = (k) => esc(ctx.uid + '-bib-' + k);
        const post = (o2 || o) && (o2 || o).content.trim() ? renderInline(ctx, (o2 || o).content) : '';
        // natbib author-year, when every key has a label like Vaswani et~al.(2017).
        if (keys.length && keys.every(k => ctx.bibAY[k])) {
          const kind = { parencite: 'citep', autocite: 'citep', textcite: 'citet', cite: 'citet' }[name.replace(/\*$/, '').toLowerCase()] ||
            name.replace(/\*$/, '').toLowerCase();
          const pre = o2 && o.content.trim() ? renderInline(ctx, o.content) + ' ' : '';
          const A = (k) => renderInline(ctx, ctx.bibAY[k].short), Y = (k) => renderInline(ctx, ctx.bibAY[k].year);
          const L = (k, inner) => `<a class="latex-cite-link" href="#${href(k)}">${inner}</a>`;
          const N = post ? ', ' + post : '';
          const last = keys.length - 1;
          let html;
          if (kind === 'citet') html = keys.map((k, n) => L(k, `${A(k)} (${Y(k)}${n === last ? N : ''})`)).join(', ');
          else if (kind === 'citep') html = `(${pre}${keys.map(k => L(k, `${A(k)}, ${Y(k)}`)).join('; ')}${N})`;
          else if (kind === 'citealp') html = `${pre}${keys.map(k => L(k, `${A(k)}, ${Y(k)}`)).join('; ')}${N}`;
          else if (kind === 'citealt') html = `${pre}${keys.map(k => L(k, `${A(k)} ${Y(k)}`)).join('; ')}${N}`;
          else if (kind === 'citeauthor') html = keys.map(k => L(k, A(k))).join(', ');
          else if (kind === 'citeyear') html = keys.map(k => L(k, Y(k))).join(', ');
          else html = `(${keys.map(k => L(k, Y(k))).join(', ')}${N})`; // citeyearpar
          return { html: `<span class="latex-cite latex-cite-ay">${html}</span>`, end: a.end };
        }
        const links = keys.map(k =>
          `<a class="latex-cite-link" href="#${href(k)}">${ctx.bib[k] || esc(k)}</a>`).join(', ');
        const note = post ? ', ' + post : '';
        return { html: `<span class="latex-cite">[${links}${note}]</span>`, end: a.end };
      }
      case 'caption': {
        const a = readArg(s, end);
        return { html: renderInline(ctx, a.content), end: a.end };
      }
      case 'begin': {
        // Inline environment (e.g. tabular inside a paragraph or cell).
        const g = readGroup(s, end); if (!g) break;
        const env = g.content.trim();
        const { bodyEnd, end: e } = findEnd(s, env, g.end);
        return { html: renderEnvironment(ctx, env, s.slice(g.end, bodyEnd)), end: e };
      }
      case 'end': {
        const g = readGroup(s, end);
        return { html: '', end: g ? g.end : end };
      }
    }

    // User macros from \newcommand / \def.
    const macro = ctx.macros[name];
    if (macro) {
      let body = macro.body;
      for (let k = 1; k <= macro.nargs; k++) {
        const a = readArg(s, end);
        body = body.split('#' + k).join(a.content);
        end = a.end;
      }
      return { html: renderInline(ctx, body), end };
    }

    if (DROP_ARGS[name] != null) {
      const o = readOptional(s, end); if (o) end = o.end;
      for (let k = 0; k < DROP_ARGS[name]; k++) {
        const g = readGroup(s, end); if (!g) break;
        end = g.end;
      }
      return { html: '', end };
    }

    // Unknown: keep the text of any immediately following {arguments}.
    window.hatexUnknownCommand = name; // superRA: flag lossy table previews.
    let html = '';
    const o = readOptional(s, end);
    if (o && s[end] === '[') end = o.end;
    while (s[end] === '{') {
      const g = readGroup(s, end);
      html += renderInline(ctx, g.content);
      end = g.end;
    }
    return { html, end };
  }

  function unescapeUrl(u) {
    return u.trim().replace(/\\([#%&_~$])/g, '$1');
  }

  let userColors = {};
  function safeColor(c, model) {
    c = String(c || '').trim();
    if (model && /html/i.test(model) && /^[0-9a-fA-F]{6}$/.test(c)) return '#' + c;
    const named = (n) => userColors[n] || (/^[a-zA-Z]+$/.test(n) ? n : null);
    const mix = /^([a-zA-Z0-9]+)!(\d+)/.exec(c); // xcolor "red!60"
    if (mix && named(mix[1])) return `color-mix(in srgb, ${named(mix[1])} ${mix[2]}%, white)`;
    return named(c) || 'inherit';
  }

  // A post is the author's own, but a link should still only be able to point
  // somewhere — not run something.
  function safeUrl(u) {
    const v = String(u || '').trim();
    return /^(?:https?:|mailto:|tel:|#|\/|\.{0,2}\/|[^:]*$)/i.test(v) ? v : '#';
  }

  function imageTag(path, opts) {
    const style = [];
    const width = /(?:^|,)\s*width\s*=\s*([\d.]*)\s*\\(linewidth|textwidth|columnwidth|hsize)/.exec(opts);
    if (width) style.push(`width:${Math.round((parseFloat(width[1] || '1')) * 100)}%`);
    else {
      const abs = /(?:^|,)\s*width\s*=\s*([\d.]+)\s*(cm|mm|in|pt|em|px)/.exec(opts);
      if (abs) style.push(`width:${abs[1]}${abs[2]}`);
    }
    const height = /(?:^|,)\s*height\s*=\s*([\d.]+)\s*(cm|mm|in|pt|em|px)/.exec(opts);
    if (height) style.push(`height:${height[1]}${height[2]}`);
    const scale = /(?:^|,)\s*scale\s*=\s*([\d.]+)/.exec(opts);
    if (scale && !width) style.push(`width:${Math.min(100, Math.round(parseFloat(scale[1]) * 100))}%`);
    const alt = path.split('/').pop();
    return `<img class="latex-img" src="${esc(path)}" alt="${esc(alt)}" loading="lazy"${style.length ? ` style="${style.join(';')}"` : ''}>`;
  }

  window.parseLatex = parseLatex;
})();

// ── src/extend.js ──
// Document classes and environments the core renderer (latex.js) doesn't
// know, added around it: two-column documents and multicols, beamer slide
// decks (frames, blocks, columns, title page), and vertical Chinese text
// (guji, vertical) with two-line interlinear notes (\jiazhu).
//
// The source is rewritten so that each boundary becomes an unnumbered
// heading holding a marker, \subsubsection*{@@HX…@@}. The core then renders
// the whole document as usual, so labels, citations and equation numbers
// stay document-wide, and the marker headings in its HTML are finally
// turned into wrappers. Rewrites keep the line count, so data-line
// attributes still point at the right source lines.
//
// window.hatexExtend = { prepare(source, options) → { source, info }, finish(html, info, inline) → html }
(function () {
  'use strict';

  const mark = (kind, arg, text) => `\\subsubsection*{@@HX${kind}${arg ? ' ' + arg : ''}@@${text || ''}}`;
  const lines = (s) => (s.match(/\n/g) || []).length;

  // Comments and verbatim-like content blanked to spaces, positions kept, so
  // searches never match inside them while edits still apply to the source.
  function masked(src) {
    const blank = (m) => m.replace(/[^\n]/g, ' ');
    return src
      .replace(/\\begin\{(verbatim\*?|lstlisting|minted)\}[\s\S]*?\\end\{\1\}/g, blank)
      .replace(/\\(?:verb\*?|lstinline)([^a-zA-Z\s{])[\s\S]*?\1/g, blank)
      .replace(/(^|[^\\])(%[^\n]*)/g, (m, p, c) => p + blank(c));
  }

  // {…} starting at i (after optional spaces and at most one line break).
  function group(m, src, i) {
    const ws = /^[ \t]*\n?[ \t]*/.exec(m.slice(i))[0];
    let j = i + ws.length;
    if (m[j] !== '{') return null;
    for (let k = j, depth = 0; k < m.length; k++) {
      const c = m[k];
      if (c === '\\') { k++; continue; }
      if (c === '{') depth++;
      else if (c === '}' && --depth === 0) return { text: src.slice(j + 1, k), end: k + 1 };
    }
    return null;
  }
  // […] or <…> starting at i (after optional spaces).
  function bracket(m, src, i, open, close) {
    const ws = /^[ \t]*/.exec(m.slice(i))[0];
    const j = i + ws.length;
    if (m[j] !== open) return null;
    for (let k = j + 1, depth = 0; k < m.length; k++) {
      const c = m[k];
      if (c === '{') depth++;
      else if (c === '}') depth--;
      else if (c === close && depth <= 0) return { text: src.slice(j + 1, k), end: k + 1 };
    }
    return null;
  }

  function prepare(source, options) {
    options = options || {};
    let src = String(source || '').replace(/\r\n?/g, '\n');
    // \frame{\titlepage} is the short form of a title frame.
    src = src.replace(/\\frame\s*\{\s*\\(titlepage|maketitle)\s*\}/g, '\\begin{frame}\\$1\\end{frame}');
    const m = masked(src);
    const info = { twocolumn: false, beamer: false, meta: {}, sections: [], size: [768, 576], paper: null, titleBlock: options.titleBlock !== false };
    const edits = []; // [start, end, replacement]
    const edit = (start, end, repl) => {
      const orig = src.slice(start, end);
      edits.push([start, end, repl + '\n'.repeat(Math.max(0, lines(orig) - lines(repl)))]);
    };
    const each = (re, fn) => { re.lastIndex = 0; for (let x; (x = re.exec(m));) fn(x); };

    // ── Document class ──
    const cls = /\\documentclass\s*(?:\[([^\]]*)\])?\s*\{([^}]*)\}/.exec(m);
    if (cls) {
      const opts = src.slice(cls.index, cls.index + cls[0].length).match(/\[([^\]]*)\]/);
      const list = opts ? opts[1].split(',').map(s => s.trim()) : [];
      info.beamer = cls[2].trim() === 'beamer';
      const name = cls[2].trim();
      info.twocolumn = !info.beamer && (list.includes('twocolumn') ||
        // IEEE's class is two-column unless told otherwise; ACM's in its
        // proceedings formats.
        (name === 'IEEEtran' && !list.includes('onecolumn') && !list.includes('draftcls')) ||
        (name === 'acmart' && list.some(o => /^(sigconf|sigplan)$/.test(o))));
      // Slide sizes are beamer's own (in mm, 6px per mm), so text keeps the
      // same proportion to the slide in every format; W:H (for example
      // aspectratio=1:1) gives a slide about 560px tall.
      const ar = list.map(o => /^aspectratio\s*=\s*([\d.]+)(?::([\d.]+))?$/.exec(o)).find(Boolean);
      const SIZES = { 169: [160, 90], 1610: [160, 100], 149: [140, 90], 141: [148.5, 105], 54: [125, 100],
        43: [128, 96], 32: [135, 90], 219: [210, 90], 2013: [200, 130], 1: [96, 96] };
      let mm = ar && !ar[2] && SIZES[ar[1]];
      if (ar && ar[2] && +ar[1] > 0 && +ar[2] > 0) mm = [93 * ar[1] / ar[2], 93];
      mm = mm || SIZES[43];
      info.size = [Math.round(mm[0] * 6), Math.round(mm[1] * 6)];
      edit(cls.index, cls.index + cls[0].length, '');
    }
    if (!info.beamer && /\\begin\{frame\}/.test(m)) info.beamer = true;
    // Conference styles that set the paper in two columns themselves: ACL
    // (and EMNLP, NAACL, which use it), AAAI, IJCAI, ICASSP/Interspeech.
    each(/\\usepackage\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}/g, (x) => {
      if (!info.beamer && x[1].split(',').some(p => /^(acl|aaai\d*|ijcai\d*|spconf)$/.test(p.trim()))) info.twocolumn = true;
    });
    each(/\\(twocolumn|onecolumn)(?![a-zA-Z])/g, (x) => {
      if (x[1] === 'twocolumn') info.twocolumn = !info.beamer;
      // \twocolumn[…] sets its argument across both columns: keep what is in
      // it, drop the brackets.
      const b = bracket(m, src, x.index + x[0].length, '[', ']');
      if (b) {
        const open = src.indexOf('[', x.index + x[0].length);
        edit(x.index, open + 1, '');
        edit(b.end - 1, b.end, '');
      } else edit(x.index, x.index + x[0].length, '');
    });
    // \vskip 0.3in: the core drops the command; the length goes too.
    each(/\\vskip\s*-?[\d.]+\s*(?:pt|in|cm|mm|em|ex|bp|pc|sp)(?:\s*(?:plus|minus)\s*-?[\d.]+\s*(?:pt|in|cm|mm|em|ex|fil+))*/g,
      (x) => edit(x.index, x.index + x[0].length, ''));
    if (!info.beamer) preparePaper(src, m, info, edit, each);
    if (!info.beamer && (options.bib || options.bbl)) prepareBibliography(src, m, info, edit, each, options);

    // ── multicols, and figure*/table* spanning both columns ──
    each(/\\begin\{multicols\*?\}/g, (x) => {
      const n = group(m, src, x.index + x[0].length);
      const pre = n && bracket(m, src, n.end, '[', ']');
      const end = pre ? pre.end : n ? n.end : x.index + x[0].length;
      const cols = Math.min(4, Math.max(1, parseInt(n && n.text, 10) || 2));
      edit(x.index, end, (pre ? '\\par ' + pre.text + '\\par ' : '') + mark('COLS', String(cols)));
    });
    each(/\\end\{multicols\*?\}/g, (x) => edit(x.index, x.index + x[0].length, mark('COLSEND')));
    each(/\\columnbreak(?![a-zA-Z])/g, (x) => edit(x.index, x.index + x[0].length, mark('COLBREAK')));
    each(/\\begin\{(figure|table)\*\}/g, (x) => edit(x.index, x.index, mark('SPAN') + ' '));
    each(/\\end\{(figure|table)\*\}/g, (x) => edit(x.index + x[0].length, x.index + x[0].length, ' ' + mark('SPANEND')));

    // ── Blocks and columns (beamer's, usable anywhere) ──
    each(/\\begin\{(block|alertblock|exampleblock)\}/g, (x) => {
      const t = group(m, src, x.index + x[0].length);
      const kind = { block: 'plain', alertblock: 'alert', exampleblock: 'example' }[x[1]];
      edit(x.index, t ? t.end : x.index + x[0].length, mark('BLOCK', kind, t ? t.text : ''));
    });
    each(/\\end\{(block|alertblock|exampleblock)\}/g, (x) => edit(x.index, x.index + x[0].length, mark('BLOCKEND')));
    each(/\\begin\{columns\}/g, (x) => {
      const o = bracket(m, src, x.index + x[0].length, '[', ']');
      const top = o && /\b[tT]\b/.test(o.text);
      edit(x.index, o ? o.end : x.index + x[0].length, mark('COLUMNS', top ? 'top' : ''));
    });
    each(/\\end\{columns\}/g, (x) => edit(x.index, x.index + x[0].length, mark('COLUMNSEND')));
    each(/\\begin\{column\}/g, (x) => {
      const o = bracket(m, src, x.index + x[0].length, '[', ']');
      const w = group(m, src, o ? o.end : x.index + x[0].length);
      const f = w && /^\s*([\d.]*)\s*\\(?:textwidth|linewidth|columnwidth|paperwidth)/.exec(w.text);
      const pct = f ? Math.round(parseFloat(f[1] || '1') * 1000) / 10 : 0;
      edit(x.index, w ? w.end : x.index + x[0].length, mark('COLUMN', pct ? String(pct) : ''));
    });
    each(/\\end\{column\}/g, (x) => edit(x.index, x.index + x[0].length, mark('COLUMNEND')));

    // ── Vertical text: guji (a manuscript-scroll page) and vertical ──
    each(/\\begin\{(guji|vertical)\}/g, (x) => {
      const o = bracket(m, src, x.index + x[0].length, '[', ']');
      const chars = o && parseInt(o.text, 10);
      edit(x.index, o ? o.end : x.index + x[0].length, mark(x[1] === 'guji' ? 'GUJI' : 'VERT', chars > 0 ? String(chars) : ''));
    });
    each(/\\end\{(guji|vertical)\}/g, (x) => edit(x.index, x.index + x[0].length, mark(x[1] === 'guji' ? 'GUJIEND' : 'VERTEND')));
    // \jiazhu{…}: a two-line interlinear note. It rides through the core
    // renderer as small caps with a marker, and becomes its own span later.
    each(/\\jiazhu(?![a-zA-Z])/g, (x) => {
      const g = group(m, src, x.index + x[0].length);
      if (g) edit(x.index, g.end, '\\textsc{@@HXJZ@@' + g.text + '}');
    });

    if (info.beamer) prepareBeamer(src, m, info, edit, each);

    edits.sort((a, b) => b[0] - a[0] || b[1] - a[1]);
    for (const [s, e, r] of edits) src = src.slice(0, s) + r + src.slice(e);
    // Appended, not prepended, so every line keeps its number.
    if (info.beamer) src += '\n\\definecolor{hxalert}{HTML}{B3261E}';
    return { source: src, info };
  }

  // ── Papers: the title block ──
  // \title, \author (\and, \And, \AND, \thanks), \date, AAAI's \affiliations,
  // and ICML's \icmltitle / \icmlauthor / \icmlaffiliation, shown where
  // \maketitle (or \icmltitle) stands. The core drops them all otherwise.
  function preparePaper(src, m, info, edit, each) {
    const p = { title: null, author: null, date: null, affiliations: null, icml: null, at: -1 };
    const arg = (x) => {
      const short = bracket(m, src, x.index + x[0].length, '[', ']');
      return group(m, src, short ? short.end : x.index + x[0].length);
    };
    const authors = []; // every \author, for ACM's one-per-author style
    each(/\\(title|author|date|affiliations)(?![a-zA-Z])/g, (x) => {
      const g = arg(x); if (!g) return;
      p[x[1]] = g.text;
      if (x[1] === 'author') authors.push({ at: x.index, name: g.text, lines: [] });
      edit(x.index, g.end, '');
    });
    // ACM: \email, \affiliation{\institution{…}\city{…}…} and \orcid follow
    // the \author they belong to.
    each(/\\(email|affiliation|additionalaffiliation|orcid)(?![a-zA-Z])/g, (x) => {
      const g = group(m, src, x.index + x[0].length); if (!g) return;
      const owner = authors.filter(a => a.at < x.index).pop();
      if (owner && x[1] !== 'orcid') {
        const parts = [];
        g.text.replace(/\\(institution|department|city|state|country)\s*\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}/g, (all, k, v) => { parts.push(v.trim()); return ''; });
        owner.lines.push(x[1] === 'email' ? `\\texttt{${g.text.trim()}}` : parts.length ? parts.join(', ') : g.text.trim());
      }
      edit(x.index, g.end, '');
    });
    if (authors.length > 1 || authors.some(a => a.lines.length)) p.authors = authors;
    each(/\\begin\{CCSXML\}[\s\S]*?\\end\{CCSXML\}/g, (x) => edit(x.index, x.index + x[0].length, ''));
    each(/\\(ccsdesc|acmBooktitle|acmConference|acmDOI|acmISBN|acmPrice|acmYear|copyrightyear|setcopyright|received|settopmatter|shortauthors)(?![a-zA-Z])\*?/g, (x) => {
      let i = x.index + x[0].length;
      for (let n = 0; n < 4; n++) {
        const o = bracket(m, src, i, '[', ']'); if (o) { i = o.end; continue; }
        const g = /^\s*\{/.test(m.slice(i, i + 40)) ? group(m, src, i) : null; if (g) { i = g.end; continue; }
        break;
      }
      edit(x.index, i, '');
    });
    each(/\\keywords(?![a-zA-Z])/g, (x) => {
      const g = group(m, src, x.index + x[0].length); if (!g) return;
      edit(x.index, g.end, `\\par\\noindent\\textbf{Keywords:} ${g.text.replace(/\s*\n\s*/g, ' ')}\\par`);
    });
    // ICML
    const icml = { authors: [], affils: [], symbols: {}, corr: [] };
    each(/\\icmltitle(?![a-zA-Z])/g, (x) => {
      const g = group(m, src, x.index + x[0].length); if (!g) return;
      p.title = g.text; if (p.at < 0) p.at = x.index;
      edit(x.index, g.end, '');
    });
    each(/\\icmlauthor(?![a-zA-Z])/g, (x) => {
      const a = group(m, src, x.index + x[0].length), b = a && group(m, src, a.end); if (!b) return;
      icml.authors.push({ name: a.text, keys: b.text.split(',').map(k => k.trim()).filter(Boolean) });
      edit(x.index, b.end, '');
    });
    each(/\\icmlaffiliation(?![a-zA-Z])/g, (x) => {
      const a = group(m, src, x.index + x[0].length), b = a && group(m, src, a.end); if (!b) return;
      icml.affils.push({ key: a.text.trim(), text: b.text });
      edit(x.index, b.end, '');
    });
    each(/\\icmlsetsymbol(?![a-zA-Z])/g, (x) => {
      const a = group(m, src, x.index + x[0].length), b = a && group(m, src, a.end); if (!b) return;
      icml.symbols[a.text.trim()] = b.text.trim();
      edit(x.index, b.end, '');
    });
    each(/\\icmlcorrespondingauthor(?![a-zA-Z])/g, (x) => {
      const a = group(m, src, x.index + x[0].length), b = a && group(m, src, a.end); if (!b) return;
      icml.corr.push(`${a.text} (${b.text})`);
      edit(x.index, b.end, '');
    });
    // The rest of ICML's title-block commands carry nothing to show.
    each(/\\(icmltitlerunning|icmlkeywords|printAffiliationsAndNotice)(?![a-zA-Z])/g, (x) => {
      const g = group(m, src, x.index + x[0].length);
      edit(x.index, g ? g.end : x.index + x[0].length, '');
    });
    each(/\\(begin|end)\{icmlauthorlist\}/g, (x) => edit(x.index, x.index + x[0].length, ''));
    if (icml.authors.length) p.icml = icml;
    each(/\\maketitle(?![a-zA-Z])/g, (x) => {
      if (p.at < 0) {
        // ACM writes the abstract before \maketitle; the title still comes first.
        const doc = m.indexOf('\\begin{document}');
        const abs = m.indexOf('\\begin{abstract}', doc < 0 ? 0 : doc);
        p.at = abs >= 0 && abs < x.index ? abs : x.index;
      }
      edit(x.index, x.index + x[0].length, '');
    });
    if (p.at >= 0 && info.titleBlock && (p.title || p.author || p.icml || p.authors)) {
      info.paper = p;
      edit(p.at, p.at, mark('TITLEBLOCK'));
    }
  }

  // Top-level {…} after position i in plain text (no masking needed here).
  function braced(t, i) {
    if (t[i] !== '{') return null;
    for (let k = i, d = 0; k < t.length; k++) {
      if (t[k] === '\\') { k++; continue; }
      if (t[k] === '{') d++;
      else if (t[k] === '}' && --d === 0) return { text: t.slice(i + 1, k), end: k + 1 };
    }
    return null;
  }

  // IEEE: \IEEEauthorblockN{name}\IEEEauthorblockA{affiliation} → name \\ affiliation
  function ieee(t) {
    for (const [cmd, after] of [['\\IEEEauthorblockN', '\\\\ '], ['\\IEEEauthorblockA', '']]) {
      let out = '', i = 0;
      for (let k; (k = t.indexOf(cmd, i)) >= 0;) {
        const g = braced(t, k + cmd.length + (/^\s*/.exec(t.slice(k + cmd.length))[0].length));
        if (!g) break;
        out += t.slice(i, k) + g.text + after;
        i = g.end;
      }
      t = out + t.slice(i);
    }
    return t;
  }

  function titleBlock(p, inline) {
    const notes = [];
    const SYM = ['*', '†', '‡', '§', '¶', '‖'];
    // \thanks{…} becomes a symbol, and its text a note under the authors.
    const thanks = (t) => {
      let out = '', i = 0;
      for (let k; (k = t.indexOf('\\thanks', i)) >= 0;) {
        const g = braced(t, k + 7 + (/^\s*/.exec(t.slice(k + 7))[0].length));
        if (!g) break;
        const sym = SYM[notes.length % SYM.length];
        notes.push(`<span class="hatex-sym">${sym}</span>${inline(g.text)}`);
        out += t.slice(i, k) + `\\textsuperscript{${sym}}`;
        i = g.end;
      }
      return out + t.slice(i);
    };
    let authors = '', affils = '';
    if (p.icml) {
      const order = [];
      p.icml.authors.forEach(a => a.keys.forEach(k => { if (!p.icml.symbols[k] && !order.includes(k)) order.push(k); }));
      const used = new Set();
      authors = p.icml.authors.map(a => {
        const marks = a.keys.map(k => { if (p.icml.symbols[k]) { used.add(k); return p.icml.symbols[k]; } const n = order.indexOf(k); return n >= 0 ? String(n + 1) : ''; })
          .filter(Boolean).join(',');
        return `<span class="hatex-author-name">${inline(a.name)}${marks ? `<sup>${marks}</sup>` : ''}</span>`;
      }).join('<span class="hatex-author-sep">, </span>');
      authors = `<div class="hatex-authors hatex-authors-inline">${authors}</div>`;
      affils = order.map((k, n) => {
        const af = p.icml.affils.find(a => a.key === k);
        return af ? `<div><sup>${n + 1}</sup>${inline(af.text)}</div>` : '';
      }).join('');
      if (used.has('equal') || Object.keys(p.icml.symbols).some(k => used.has(k))) {
        Object.keys(p.icml.symbols).filter(k => used.has(k)).forEach(k =>
          notes.push(`<span class="hatex-sym">${p.icml.symbols[k]}</span>${k === 'equal' ? 'Equal contribution' : inline(k)}`));
      }
      if (p.icml.corr.length) notes.push('Correspondence to: ' + p.icml.corr.map(c => inline(c)).join('; '));
    } else if (p.authors) {
      authors = '<div class="hatex-authors">' + p.authors.map(a =>
        `<div class="hatex-author"><div class="hatex-author-name">${inline(thanks(a.name))}</div>` +
        (a.lines.length ? `<div class="hatex-author-affil">${a.lines.map(l => inline(l)).join('<br>')}</div>` : '') + '</div>').join('') + '</div>';
    } else if (p.author && /\\affiliations(?![a-zA-Z{])/.test(p.author)) {
      // IJCAI: \author{A \and B \affiliations … \emails …}
      const [names, rest] = p.author.split(/\\affiliations(?![a-zA-Z])/);
      const [aff, emails] = rest.split(/\\emails(?![a-zA-Z])/);
      authors = `<div class="hatex-authors hatex-authors-inline">${thanks(names).split(/\\(?:and|And|AND)(?![a-zA-Z])/).map(n => `<span class="hatex-author-name">${inline(n.trim())}</span>`).join('<span class="hatex-author-sep">, </span>')}</div>`;
      affils = aff.split(/\\\\(?:\s*\[[^\]]*\])?/).map(l => l.trim()).filter(Boolean).map(l => `<div>${inline(l)}</div>`).join('') +
        (emails && emails.trim() ? `<div>${inline(emails.trim())}</div>` : '');
    } else if (p.author) {
      const blocks = thanks(ieee(p.author)).split(/\\(?:and|And|AND)(?![a-zA-Z])/).map(b => b.trim()).filter(Boolean);
      authors = '<div class="hatex-authors">' + blocks.map(b => {
        const lines = b.split(/\\\\(?:\s*\[[^\]]*\])?/).map(l => l.trim()).filter(Boolean);
        return `<div class="hatex-author"><div class="hatex-author-name">${inline(lines[0] || '')}</div>` +
          (lines.length > 1 ? `<div class="hatex-author-affil">${lines.slice(1).map(l => inline(l)).join('<br>')}</div>` : '') + '</div>';
      }).join('') + '</div>';
      if (p.affiliations) affils = p.affiliations.split(/\\\\(?:\s*\[[^\]]*\])?/).map(l => l.trim()).filter(Boolean).map(l => `<div>${inline(l)}</div>`).join('');
    }
    const title = p.title ? `<div class="hatex-title" role="heading" aria-level="1">${inline(thanks(p.title).replace(/\\\\(?:\s*\[[^\]]*\])?/g, ' '))}</div>` : '';
    const date = p.date && p.date.trim() && !/^\\today\s*$/.test(p.date.trim()) ? `<div class="hatex-date">${inline(p.date)}</div>` : '';
    return `<div class="hatex-span hatex-titleblock">${title}${authors}` +
      (affils ? `<div class="hatex-affiliations">${affils}</div>` : '') + date +
      (notes.length ? `<div class="hatex-title-notes">${notes.map(n => `<div>${n}</div>`).join('')}</div>` : '') + '</div>';
  }

  // ── Papers: the bibliography from a .bbl or a .bib ──
  // \bibliography{…} (or biblatex's \printbibliography) is replaced by the
  // .bbl as given, or by a thebibliography built from the .bib with the
  // entries the text cites: author-year labels for natbib's \citep/\citet
  // styles, numbers otherwise. It is set on one line, so the lines after it
  // keep their numbers.
  function prepareBibliography(src, m, info, edit, each, options) {
    const at = /\\(?:bibliography\s*\{[^}]*\}|printbibliography(?:\s*\[[^\]]*\])?)/.exec(m);
    if (!at) return;
    let bib = '';
    if (options.bbl) {
      bib = String(options.bbl).replace(/(^|[^\\])%[^\n]*/g, '$1');
    } else if (window.Bib) {
      const entries = window.Bib.parse(String(options.bib));
      const byKey = new Map(entries.map(e => [e.key, e]));
      const cited = [];
      let all = false;
      each(/\\(?:no)?cite[a-zA-Z]*\*?\s*(?:\[[^\]]*\]\s*){0,2}\{([^}]*)\}/g, (x) => {
        x[1].split(',').map(k => k.trim()).filter(Boolean).forEach(k => {
          if (k === '*') all = true; else if (!cited.includes(k)) cited.push(k);
        });
      });
      const keys = (all ? cited.concat(entries.map(e => e.key).filter(k => !cited.includes(k))) : cited).filter(k => byKey.has(k));
      const style = (/\\bibliographystyle\s*\{([^}]*)\}/.exec(m) || [])[1] || '';
      const natOpts = (/\\usepackage\s*\[([^\]]*)\]\s*\{natbib\}/.exec(m) || [])[1] || '';
      const numeric = /\bnumbers\b/.test(natOpts) || !/\\cite[pt]\b|\\citeauthor\b|\\citealp\b/.test(m) ||
        /^(plain|unsrt|abbrv|alpha)$|^(ieee|IEEE|splncs|ACM-Reference-Format)/.test(style.trim());
      const last = (a) => a.replace(/[{}]/g, '').trim().split(/\s+/).pop() || '';
      const year = (e) => (e.fields.year || (e.fields.date || '').slice(0, 4) || '').replace(/[^\d]/g, '') || 'n.d.';
      const shortOf = (e) => {
        const a = window.Bib.authorList(e.fields.author || e.fields.editor || '').map(last);
        return a.length === 0 ? (e.fields.title || e.key).split(/\s+/).slice(0, 3).join(' ') :
          a.length === 1 ? a[0] : a.length === 2 ? `${a[0]} and ${a[1]}` : `${a[0]} et~al.`;
      };
      let list = keys.map(k => byKey.get(k));
      if (!numeric) list.sort((a, b) => shortOf(a).localeCompare(shortOf(b)) || year(a).localeCompare(year(b)));
      const seen = {};
      list.forEach(e => { const t = shortOf(e) + '|' + year(e); seen[t] = (seen[t] || 0) + 1; });
      const n = {};
      const items = list.map(e => {
        const text = window.Bib.format(e).replace(/^\\bibitem\{[^}]*\}\s*/, '');
        let label = '';
        if (!numeric) {
          const t = shortOf(e) + '|' + year(e);
          const suffix = seen[t] > 1 ? String.fromCharCode(97 + (n[t] = (n[t] || 0) + 1) - 1) : '';
          label = `[${shortOf(e)}(${year(e)}${suffix})]`;
        }
        return `\\bibitem${label}{${e.key}} ${text}`;
      });
      if (items.length) bib = `\\begin{thebibliography}{${items.length}} ${items.join(' ')} \\end{thebibliography}`;
    }
    if (bib) edit(at.index, at.index + at[0].length, bib.replace(/\s*\n\s*/g, ' ').trim());
  }

  function prepareBeamer(src, m, info, edit, each) {
    // Title page data; the core drops \title and friends, so they are kept here.
    each(/\\(title|subtitle|author|institute|date)(?![a-zA-Z])/g, (x) => {
      const short = bracket(m, src, x.index + x[0].length, '[', ']');
      const g = group(m, src, short ? short.end : x.index + x[0].length);
      if (!g) return;
      info.meta[x[1]] = g.text;
      if (short) info.meta[x[1] + 'Short'] = short.text;
      edit(x.index, g.end, '');
    });
    // Sections live between frames: they feed \tableofcontents.
    each(/\\(section|subsection)\*?(?![a-zA-Z])/g, (x) => {
      const short = bracket(m, src, x.index + x[0].length, '[', ']');
      const g = group(m, src, short ? short.end : x.index + x[0].length);
      if (!g) return;
      if (x[1] === 'section') info.sections.push(short ? short.text : g.text);
      edit(x.index, g.end, '');
    });
    // Frames.
    let n = 0;
    each(/\\begin\{frame\}/g, (x) => {
      let i = x.index + x[0].length;
      const ov = bracket(m, src, i, '<', '>'); if (ov) i = ov.end;
      const opt = bracket(m, src, i, '[', ']'); if (opt) i = opt.end;
      const title = group(m, src, i); if (title) i = title.end;
      const sub = title && group(m, src, i); if (sub) i = sub.end;
      const flags = [];
      if (opt) {
        const o = opt.text.split(',').map(s => s.trim());
        if (o.includes('plain')) flags.push('plain');
        if (o.includes('t')) flags.push('top');
        if (o.includes('b')) flags.push('bottom');
      }
      n++;
      edit(x.index, i, mark('SLIDE', [n].concat(flags).join(' ')) +
        (title ? mark('TITLE', '', title.text) : '') + (sub ? mark('SUBTITLE', '', sub.text) : ''));
    });
    each(/\\end\{frame\}/g, (x) => edit(x.index, x.index + x[0].length, mark('SLIDEEND')));
    each(/\\(frametitle|framesubtitle)(?![a-zA-Z])/g, (x) => {
      const ov = bracket(m, src, x.index + x[0].length, '<', '>');
      const g = group(m, src, ov ? ov.end : x.index + x[0].length);
      if (g) edit(x.index, g.end, mark(x[1] === 'frametitle' ? 'TITLE' : 'SUBTITLE', '', g.text));
    });
    each(/\\(titlepage|maketitle)(?![a-zA-Z])/g, (x) => edit(x.index, x.index + x[0].length, mark('TITLEPAGE')));
    each(/\\tableofcontents(?![a-zA-Z])(\s*\[[^\]]*\])?/g, (x) => edit(x.index, x.index + x[0].length, mark('TOC')));
    // Overlays: every step is shown at once.
    each(/\\pause(?![a-zA-Z])(\s*\[[^\]]*\])?/g, (x) => edit(x.index, x.index + x[0].length, ''));
    each(/(\\(?:item|only|onslide|uncover|visible|invisible|alt|temporal|alert|structure|action|textbf|textit|emph|color|textcolor|includegraphics|frametitle|framesubtitle|begin\{(?:block|alertblock|exampleblock|itemize|enumerate)\})\*?)\s*<[^<>{}\n$\\]*>/g,
      (x) => edit(x.index + x[1].length, x.index + x[0].length, ''));
    each(/\\onslide(?![a-zA-Z])(?!\s*[<{])/g, (x) => edit(x.index, x.index + x[0].length, ''));
    each(/\\(note)(?![a-zA-Z])/g, (x) => {
      const o = bracket(m, src, x.index + x[0].length, '[', ']');
      const g = group(m, src, o ? o.end : x.index + x[0].length);
      if (g) edit(x.index, g.end, '');
    });
    each(/\\alert(?![a-zA-Z])/g, (x) => edit(x.index, x.index + x[0].length, '\\textcolor{hxalert}'));
    each(/\\structure(?![a-zA-Z])/g, (x) => edit(x.index, x.index + x[0].length, '\\textbf'));
  }

  // ── HTML ──
  const MARK_RE = /<h4\b[^>]*>\s*(?:<span class="latex-line"[^>]*><\/span>\s*)*@@HX([A-Z]+)(?: ([^@]*))?@@\s*([\s\S]*?)<\/h4>/g;

  function wrappers(html) {
    return html.replace(MARK_RE, (all, kind, arg = '', text) => {
      switch (kind) {
        case 'COLS': return `<div class="hatex-cols hatex-multicols" style="--hx-cols:${+arg || 2}"><div class="hatex-cols-flow">`;
        case 'COLSEND': return '</div></div>';
        case 'COLBREAK': return '<div class="hatex-colbreak"></div>';
        case 'SPAN': return '<div class="hatex-span">';
        case 'SPANEND': return '</div>';
        case 'BLOCK': return `<div class="hatex-block ${arg}">` + (text.trim() ? `<div class="hatex-block-title">${text}</div>` : '') + '<div class="hatex-block-body">';
        case 'BLOCKEND': return '</div></div>';
        case 'COLUMNS': return `<div class="hatex-columns${arg ? ' ' + arg : ''}">`;
        case 'COLUMN': return `<div class="hatex-column"${+arg ? ` style="flex:0 1 ${+arg}%"` : ''}>`;
        case 'COLUMNEND': case 'COLUMNSEND': return '</div>';
        case 'GUJI': return `<div class="hatex-guji-wrap"><div class="hatex-guji"${+arg ? ` style="--hx-guji-chars:${+arg}"` : ''}>`;
        case 'GUJIEND': return '</div></div>';
        case 'VERT': return `<div class="hatex-vertical-wrap"><div class="hatex-vertical"${+arg ? ` style="--hx-guji-chars:${+arg}"` : ''}>`;
        case 'VERTEND': return '</div></div>';
        default: return all; // slide markers, handled by deck()
      }
    });
  }

  // Old books have no modern punctuation: a reader marks a full stop with a
  // small circle beside the character (句) and a pause with a dot (讀), and
  // there are no quotation or title marks. Inside guji, punctuation becomes
  // those marks (the original character stays in the text for copying).
  const HEAD = '<h4\\b[^>]*>\\s*(?:<span class="latex-line"[^>]*><\\/span>\\s*)*';
  const GUJI_RE = new RegExp('(' + HEAD + '@@HXGUJI(?: [^@]*)?@@[\\s\\S]*?<\\/h4>)([\\s\\S]*?)(' + HEAD + '@@HXGUJIEND@@)', 'g');
  function judou(body) {
    return body.replace(/(<[^>]*>)|([，、；：,;:])|([。！？.!?])|([「」『』《》〈〉“”‘’·])/g, (all, tag, dou, ju) =>
      tag ? tag : dou ? `<span class="hatex-dou">${dou}</span>` : ju ? `<span class="hatex-ju">${ju}</span>` : '');
  }

  function finish(html, info, inline) {
    html = html.replace(MARK_RE, (all, kind) => kind === 'TITLEBLOCK' ? (info.paper ? titleBlock(info.paper, inline) : '') : all);
    html = html.replace(GUJI_RE, (all, open, body, close) => open + judou(body) + close);
    html = html.replace(/<span class="latex-sc">@@HXJZ@@/g, '<span class="hatex-jiazhu">');
    html = wrappers(html);
    if (info.beamer) return deck(html, info, inline);
    if (info.twocolumn) html = `<div class="hatex-cols hatex-twocolumn"><div class="hatex-cols-flow">${html}</div></div>`;
    return html;
  }

  function deck(html, info, inline) {
    const [W, H] = info.size;
    const meta = {};
    for (const k of ['title', 'subtitle', 'author', 'institute', 'date', 'titleShort', 'authorShort']) {
      if (info.meta[k] != null) meta[k] = inline(info.meta[k].replace(/\s*\\and(?![a-zA-Z])\s*/g, ', ').replace(/\\inst\s*\{([^}]*)\}/g, '\\textsuperscript{$1}'));
    }
    const parts = html.split(/<h4\b[^>]*>\s*(?:<span class="latex-line"[^>]*><\/span>\s*)*@@HXSLIDE ([^@]*)@@\s*<\/h4>/);
    let before = parts[0], after = '';
    const slides = [];
    for (let i = 1; i < parts.length; i += 2) {
      const flags = parts[i].split(' ');
      let body = parts[i + 1] || '';
      const end = body.search(/<h4\b[^>]*>\s*(?:<span class="latex-line"[^>]*><\/span>\s*)*@@HXSLIDEEND@@/);
      if (end >= 0) {
        const rest = body.slice(end).replace(/^<h4\b[^>]*>[\s\S]*?<\/h4>/, '');
        body = body.slice(0, end);
        if (i + 2 >= parts.length) after = rest; else if (rest.trim()) body += rest;
      }
      let title = '', subtitle = '', titlepage = false;
      body = body.replace(MARK_RE, (all, kind, arg, text) => {
        if (kind === 'TITLE') { if (!title) title = text; return ''; }
        if (kind === 'SUBTITLE') { if (!subtitle) subtitle = text; return ''; }
        if (kind === 'TITLEPAGE') { titlepage = true; return titlePage(meta); }
        if (kind === 'TOC') return '<ul class="hatex-toc">' + info.sections.map(s => `<li>${inline(s)}</li>`).join('') + '</ul>';
        return all;
      });
      slides.push({ flags, title, subtitle, titlepage, body });
    }
    const N = slides.length;
    const foot = meta.authorShort || meta.author || '';
    const shortTitle = meta.titleShort || meta.title || '';
    const out = slides.map((s, k) => {
      const cls = ['hatex-slide'].concat(s.flags.slice(1)).concat(s.titlepage ? ['titlepage'] : []).join(' ');
      // Classed divs rather than header/footer/section/h1, so a page's own
      // element styles can't leak into the slides.
      const head = s.title ? `<div class="hatex-slide-title" role="heading" aria-level="2">${s.title}${s.subtitle ? `<small>${s.subtitle}</small>` : ''}</div>` : '';
      const plain = s.flags.includes('plain') || s.titlepage;
      const footer = plain ? '' : `<div class="hatex-slide-foot"><span>${foot}</span><span>${shortTitle}</span><span>${k + 1} / ${N}</span></div>`;
      return `<div class="hatex-slide-frame"><div class="${cls}" role="group" aria-roledescription="slide" aria-label="${k + 1} / ${N}" data-slide="${k + 1}">${head}` +
        `<div class="hatex-slide-body"><div class="hatex-slide-content">${s.body}</div></div>${footer}</div></div>`;
    }).join('');
    return (before.trim() ? before : '') +
      `<div class="hatex-deck" data-w="${W}" data-h="${H}" style="--hx-ratio:${W}/${H}">${out}</div>` + after;
  }

  function titlePage(meta) {
    const row = (k, attrs) => meta[k] ? `<div class="hatex-tp-${k}"${attrs || ''}>${meta[k]}</div>` : '';
    return '<div class="hatex-titlepage">' + row('title', ' role="heading" aria-level="1"') + row('subtitle') + row('author') +
      row('institute') + row('date') + '</div>';
  }

  window.hatexExtend = { prepare, finish };
})();

// ── src/lint.js ──
// Errors and warnings for a post's source, shown in the editor's Problems list.
//
// Checks: unmatched \begin/\end, unbalanced braces, unclosed $ math,
// \ref / \cite to something that doesn't exist, duplicate \label, rows whose
// cell count doesn't match the tabular's column spec, missing front matter.
//
// window.lintSource(text) → [{ line, severity: 'error'|'warning', message }]
// Image paths are checked separately by the editor (it can look in the repo).
(function () {
  'use strict';

  const lineOf = (text, pos) => text.slice(0, pos).split('\n').length;

  // Blank out verbatim-ish content and comments so the structural checks don't
  // trip over them, keeping every character position (and line) intact.
  function mask(text) {
    let out = text;
    const blank = (s) => s.replace(/[^\n]/g, ' ');
    out = out.replace(/\\begin\{(verbatim\*?|lstlisting|minted)\}[\s\S]*?\\end\{\1\}/g, blank);
    out = out.replace(/\\(?:verb\*?|lstinline)([^a-zA-Z\s{])[\s\S]*?\1/g, blank);
    out = out.replace(/(^|[^\\])%[^\n]*/g, (m, p) => p + blank(m.slice(p.length)));
    return out;
  }

  function frontMatterProblems(text) {
    const out = [];
    const m = /^%[ \t]*---[ \t]*\n((?:%.*\n)*?)%[ \t]*---[ \t]*(?:\n|$)/.exec(text);
    if (!m) {
      out.push({ line: 1, severity: 'warning',
        message: 'No front matter: add a "% ---" block with title, date and tag' });
      return out;
    }
    const fields = m[1].split('\n').map(l => l.replace(/^%[ \t]?/, ''));
    const get = (k) => (fields.find(l => l.startsWith(k + ':')) || '').slice(k.length + 1).trim();
    if (!get('title')) out.push({ line: 2, severity: 'warning', message: 'Front matter has no title' });
    if (!get('date')) out.push({ line: 2, severity: 'warning', message: 'Front matter has no date' });
    else if (!/^\d{4}[-/]\d{1,2}[-/]\d{1,2}$/.test(get('date'))) {
      out.push({ line: 2, severity: 'warning', message: `Date "${get('date')}" is not YYYY-MM-DD` });
    }
    if (!get('tag')) out.push({ line: 2, severity: 'warning', message: 'Front matter has no tag (it decides the folder)' });
    return out;
  }

  function lintLatex(text) {
    const problems = [];
    const src = mask(text);

    // \begin / \end pairing
    const stack = [];
    const envRe = /\\(begin|end)\s*\{([^}]*)\}/g;
    for (let m; (m = envRe.exec(src));) {
      const name = m[2].trim();
      if (m[1] === 'begin') stack.push({ name, pos: m.index });
      else {
        const top = stack.pop();
        if (!top) problems.push({ line: lineOf(src, m.index), severity: 'error', message: `\\end{${name}} without \\begin{${name}}` });
        else if (top.name !== name) {
          problems.push({ line: lineOf(src, m.index), severity: 'error', message: `\\end{${name}} closes \\begin{${top.name}} (line ${lineOf(src, top.pos)})` });
        }
      }
    }
    stack.forEach(s => problems.push({ line: lineOf(src, s.pos), severity: 'error', message: `\\begin{${s.name}} is never closed` }));

    // braces
    const braces = [];
    for (let i = 0; i < src.length; i++) {
      if (src[i] === '\\') { i++; continue; }
      if (src[i] === '{') braces.push(i);
      else if (src[i] === '}' && !braces.pop()) {
        problems.push({ line: lineOf(src, i), severity: 'error', message: 'Unmatched "}"' });
      }
    }
    braces.slice(0, 3).forEach(i => problems.push({ line: lineOf(src, i), severity: 'error', message: 'Unclosed "{"' }));

    // $ … $ and \[ … \]
    let open = null;
    for (let i = 0; i < src.length; i++) {
      const c = src[i];
      if (c === '\\') {
        if (src[i + 1] === '[') { if (!open) open = { pos: i, kind: '\\[' }; i++; continue; }
        if (src[i + 1] === ']') { if (open && open.kind === '\\[') open = null; i++; continue; }
        i++;
        continue;
      }
      if (c === '$') {
        const dd = src[i + 1] === '$';
        const kind = dd ? '$$' : '$';
        if (open && open.kind === kind) open = null;
        else if (!open) open = { pos: i, kind };
        if (dd) i++;
      }
    }
    if (open) problems.push({ line: lineOf(src, open.pos), severity: 'error', message: `Unclosed ${open.kind === '\\[' ? '\\[ … \\]' : open.kind + ' math'}` });

    // labels, refs, citations
    const labels = new Map();
    for (let m, re = /\\label\{([^}]*)\}/g; (m = re.exec(src));) {
      const key = m[1].trim();
      if (labels.has(key)) {
        problems.push({ line: lineOf(src, m.index), severity: 'warning', message: `Duplicate \\label{${key}} (first on line ${labels.get(key)})` });
      } else labels.set(key, lineOf(src, m.index));
    }
    for (let m, re = /\\(?:eq|auto|c|C|page|name)?ref\{([^}]*)\}/g; (m = re.exec(src));) {
      m[1].split(',').map(k => k.trim()).filter(Boolean).forEach(key => {
        if (!labels.has(key)) problems.push({ line: lineOf(src, m.index), severity: 'warning', message: `Reference to unknown label "${key}"` });
      });
    }
    const bib = new Set();
    for (let m, re = /\\bibitem\s*(?:\[[^\]]*\])?\{([^}]*)\}/g; (m = re.exec(src));) bib.add(m[1].trim());
    for (let m, re = /\\(?:cite|citep|citet|parencite|textcite|autocite)(?:\[[^\]]*\])*\{([^}]*)\}/g; (m = re.exec(src));) {
      m[1].split(',').map(k => k.trim()).filter(Boolean).forEach(key => {
        if (!bib.has(key)) {
          problems.push({ line: lineOf(src, m.index), severity: 'warning',
            message: bib.size ? `Citation "${key}" has no \\bibitem` : `Citation "${key}" but the post has no thebibliography` });
        }
      });
    }

    // TikZJax runs plain TeX with Computer Modern only.
    for (let m, re = /\\begin\{(tikzpicture|tikzcd)\}([\s\S]*?)\\end\{\1\}/g; (m = re.exec(src));) {
      const bad = /[^\x00-\x7F]/.exec(m[2]);
      if (bad) {
        problems.push({ line: lineOf(src, m.index + m[0].indexOf(bad[0])), severity: 'warning',
          message: `TikZ can't typeset "${bad[0]}": pictures are compiled by plain TeX, so labels must be ASCII` });
      }
    }

    // tabular rows vs column spec
    const tabRe = /\\begin\{(tabular\*?|tabularx|tabulary|longtable)\}/g;
    for (let m; (m = tabRe.exec(src));) {
      const endIdx = src.indexOf('\\end{' + m[1] + '}', m.index);
      const body = src.slice(m.index + m[0].length, endIdx < 0 ? src.length : endIdx);
      const specM = /^\s*(?:\{[^{}]*\}\s*)?(?:\[[^\]]*\]\s*)?\{([\s\S]*?)\}/.exec(body);
      if (!specM) continue;
      let spec = specM[1].replace(/[@!><]\{[^{}]*\}/g, '').replace(/\|/g, '');
      spec = spec.replace(/\*\{(\d+)\}\{([^{}]*)\}/g, (x, n, sub) => sub.repeat(Math.min(+n, 128)));
      const cols = (spec.match(/[lcrpmbXSJ]/g) || []).length;
      if (!cols) continue;
      const rows = body.slice(specM[0].length).split(/\\\\/);
      let offset = m.index + m[0].length + specM[0].length;
      rows.forEach((row, i) => {
        const start = offset;
        offset += row.length + 2;
        const clean = row.replace(/\\(?:hline|toprule|midrule|bottomrule|addlinespace)\b/g, '')
          .replace(/\\(?:cline|cmidrule)\s*(?:\([^)]*\))?\s*\{[^}]*\}/g, '')
          .replace(/\\rowcolor\s*(?:\[[^\]]*\])?\s*\{[^}]*\}/g, '');
        if (!clean.trim() || i === rows.length - 1 && !clean.includes('&')) return;
        let count = 0, depth = 0;
        for (let j = 0; j < clean.length; j++) {
          const c = clean[j];
          if (c === '\\') { j++; continue; }
          if (c === '{') depth++;
          else if (c === '}') depth--;
          else if (c === '&' && depth === 0) count++;
        }
        let cells = count + 1;
        for (let mm, mre = /\\multicolumn\s*\{(\d+)\}/g; (mm = mre.exec(clean));) cells += +mm[1] - 1;
        if (cells !== cols) {
          problems.push({ line: lineOf(src, start + (row.length - row.trimStart().length)), severity: 'warning',
            message: `Row has ${cells} cell${cells === 1 ? '' : 's'}, but the table has ${cols} columns` });
        }
      });
    }

    return problems;
  }

  window.lintSource = function (text) {
    const problems = lintLatex(text).concat(frontMatterProblems(text));
    problems.sort((a, b) => a.line - b.line || (a.severity === b.severity ? 0 : a.severity === 'error' ? -1 : 1));
    return problems;
  };

  // Image paths a post references, for the editor to look up in the repo.
  window.referencedImages = function (text) {
    const out = [];
    const src = mask(text);
    const re = /\\includegraphics\*?\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}/g;
    for (let m; (m = re.exec(src));) {
      const path = m[1].trim();
      if (path && !/^(https?:|data:)/.test(path)) out.push({ path, line: lineOf(src, m.index) });
    }
    return out;
  };
})();

// ── src/bib.js ──
// References: parse BibTeX, fetch it for a DOI or arXiv id, and turn entries
// into the \bibitem lines the site's renderer shows.
//
// Browsers can reach doi.org's content negotiation (which also covers arXiv
// through its 10.48550 DOIs) but not arXiv's own API, so every lookup goes
// through https://doi.org/<doi> asking for application/x-bibtex.
//
// window.Bib = { parse, format, key, lookup, isLookup }
(function () {
  'use strict';

  // ── BibTeX ──
  function parse(text) {
    const entries = [];
    const re = /@(\w+)\s*\{\s*([^,\s]*)\s*,/g;
    for (let m; (m = re.exec(text));) {
      const fields = {};
      let i = m.index + m[0].length, depth = 1, key = '', value = '', inKey = true, quote = false;
      for (; i < text.length; i++) {
        const c = text[i];
        if (inKey) {
          if (c === '=') { inKey = false; value = ''; continue; }
          if (c === '}' && !key.trim()) { depth--; break; }
          if (c === ',') { key = ''; continue; }
          key += c;
          continue;
        }
        if (c === '{') { depth++; if (depth === 2) continue; }
        else if (c === '}') { depth--; if (depth === 1) continue; if (depth === 0) break; }
        else if (c === '"' && depth === 1) { quote = !quote; continue; }
        else if (c === ',' && depth === 1 && !quote) {
          fields[key.trim().toLowerCase()] = clean(value);
          key = ''; value = ''; inKey = true;
          continue;
        }
        value += c;
      }
      if (!inKey && key.trim()) fields[key.trim().toLowerCase()] = clean(value);
      entries.push({ type: m[1].toLowerCase(), key: m[2], fields });
      re.lastIndex = i;
    }
    return entries;
  }

  function clean(v) {
    return String(v).replace(/[{}]/g, '').replace(/\s+/g, ' ').trim().replace(/,$/, '');
  }

  // "Ho, Jonathan and Jain, Ajay" → ["Jonathan Ho", "Ajay Jain"]
  function authorList(raw) {
    if (!raw) return [];
    return raw.split(/\s+and\s+/i).map(a => {
      a = a.trim();
      if (a.includes(',')) {
        const [last, first] = a.split(',', 2);
        return `${first.trim()} ${last.trim()}`.trim();
      }
      return a;
    }).filter(Boolean);
  }

  // "Jonathan Ho" → "J. Ho"
  function abbreviate(name) {
    const parts = name.split(/\s+/).filter(Boolean);
    if (parts.length < 2) return name;
    const last = parts.pop();
    return parts.map(p => (p.length > 1 && !p.endsWith('.') ? p[0] + '.' : p)).join(' ') + ' ' + last;
  }

  function venueOf(e) {
    const f = e.fields;
    const arxiv = arxivIdOf(e);
    const venue = f.booktitle || f.journal || f.journaltitle || f.school || f.institution ||
      (/^arxiv$/i.test(f.publisher || '') ? '' : f.publisher);
    if (venue) return venue;
    return arxiv ? `arXiv:${arxiv}` : (f.howpublished || '');
  }

  function arxivIdOf(e) {
    const f = e.fields;
    if (f.eprint && /^\d{4}\.\d{4,5}/.test(f.eprint)) return f.eprint;
    const doi = f.doi || '';
    const m = /10\.48550\/arxiv\.(.+)$/i.exec(doi);
    if (m) return m[1];
    const url = /arxiv\.org\/(?:abs|pdf)\/([^\s/]+)/i.exec(f.url || '');
    return url ? url[1].replace(/v\d+$/, '') : '';
  }

  // A stable, readable citation key: ho2020denoising
  function key(e) {
    if (e.key && !/^https?:/i.test(e.key) && !/^10\./.test(e.key)) return e.key;
    const first = authorList(e.fields.author)[0] || '';
    const last = (first.split(/\s+/).pop() || 'ref').toLowerCase().replace(/[^a-z]/g, '');
    const year = (e.fields.year || (e.fields.date || '').slice(0, 4) || '').replace(/\D/g, '');
    const word = (e.fields.title || '').split(/\s+/)
      .map(w => w.toLowerCase().replace(/[^a-z]/g, ''))
      .find(w => w.length > 3 && !['the', 'and', 'for', 'with', 'from', 'into', 'this', 'that', 'towards'].includes(w)) || '';
    return `${last}${year}${word}` || 'ref';
  }

  // → "\bibitem{key} J. Ho, A. Jain. Title. In \emph{NeurIPS}, 2020."
  function format(e) {
    const f = e.fields;
    const authors = authorList(f.author).map(abbreviate);
    const people = authors.length > 6
      ? authors.slice(0, 3).join(', ') + ' et al.'
      : authors.join(', ');
    const title = (f.title || 'Untitled').replace(/\.$/, '');
    const venue = venueOf(e);
    const year = (f.year || (f.date || '').slice(0, 4) || '').replace(/\D/g, '');
    // Join with ". " without doubling a period ("et al." already ends with one).
    const bits = [people, title].filter(Boolean).map(x => x.replace(/\.$/, ''));
    let tail = '';
    // "In" for proceedings only: a journal is named as it is, a publisher plainly.
    if (venue) tail = /^arXiv:/i.test(venue) ? venue : f.booktitle ? `In \\emph{${venue}}` :
      (f.journal || f.journaltitle) && venue === (f.journal || f.journaltitle) ? `\\emph{${venue}}` : venue;
    if (tail && year) tail += `, ${year}`;
    else if (year) tail = year;
    return `\\bibitem{${key(e)}} ${bits.join('. ')}${tail ? '. ' + tail : ''}.`;
  }

  // ── Lookups ──
  const ARXIV = /(?:arxiv\.org\/(?:abs|pdf)\/|arxiv[:\s]+)?(\d{4}\.\d{4,5})(v\d+)?/i;
  const DOI = /(10\.\d{4,9}\/[^\s"'<>]+)/;

  function isLookup(text) {
    const t = text.trim();
    if (t.includes('@')) return false; // looks like BibTeX already
    return ARXIV.test(t) || DOI.test(t);
  }

  async function lookup(text) {
    const t = text.trim();
    let doi = (DOI.exec(t) || [])[1];
    if (!doi) {
      const a = ARXIV.exec(t);
      if (!a) throw new Error('Not a DOI or arXiv id');
      doi = `10.48550/arXiv.${a[1]}`;
    }
    doi = doi.replace(/[.,;]+$/, '');
    const resp = await fetch(`https://doi.org/${doi}`, { headers: { Accept: 'application/x-bibtex' } });
    if (!resp.ok) throw new Error(resp.status === 404 ? `Nothing found for ${doi}` : `Lookup failed (${resp.status})`);
    const bibtex = await resp.text();
    const entries = parse(bibtex);
    if (!entries.length) throw new Error('Could not read the returned BibTeX');
    return entries;
  }

  window.Bib = { parse, format, key, lookup, isLookup, authorList };
})();

// ── src/runtime.js ──
// hatex runtime: puts parseLatex() output into a page and does what the HTML
// can't do by itself — \resizebox fitting, TikZ pictures (pre-rendered SVG or
// live TikZJax), in-document links (\ref, \eqref, \cite, footnotes), copy
// buttons on code and click-to-zoom figures.
//
// window.HaTeX = { version, use, parse, render, enhance, lint, images, tikzSvgs, Bib }
(function () {
  'use strict';

  const DEFAULTS = {
    tikzSvgBase: 'tikz/', // pre-rendered pictures live at <tikzSvgBase><hash>.svg; null skips the lookup
    tikzLive: true,       // compile pictures without an SVG in the browser (TikZJax, ~6 MB on first use)
    tikzErrors: false,    // show TeX errors in place of a failed picture (listens to the console)
    tikzjaxBase: 'https://cdn.jsdelivr.net/npm/@drgrice1/tikzjax@1.0.0-beta24/dist/',
    copyButtons: true,
    deckBar: true,        // the bar above a deck: slide count, double-click hint, Present button
    zoom: true,
    animate: true,        // false: links jump without scrolling or flashing, zoom has no fade
  };
  const hasDOM = typeof document !== 'undefined';
  const optionsOf = new WeakMap(); // root element → options it was enhanced with

  // Hand in KaTeX / Prism where they aren't globals (Node, bundlers).
  function use(libs) {
    if (libs && libs.katex) window.katex = libs.katex;
    if (libs && libs.Prism) window.Prism = libs.Prism;
    return HaTeX;
  }

  // options: { bib, bbl } (the text of a .bib or .bbl file, for
  // \bibliography{…}) and titleBlock (false leaves out \maketitle's block).
  function parse(source, options) {
    const X = window.hatexExtend;
    if (!X) return window.parseLatex(source);
    const { source: prepared, info } = X.prepare(source, options);
    return X.finish(window.parseLatex(prepared), info, inline);
  }

  // A fragment (a title, an author line) rendered without its paragraph.
  function inline(tex) {
    return window.parseLatex(tex).trim()
      .replace(/<span class="latex-line"[^>]*><\/span>/g, '')
      .replace(/^<p\b[^>]*>([\s\S]*)<\/p>$/, '$1').trim();
  }

  function render(target, source, options) {
    const root = typeof target === 'string' ? document.querySelector(target) : target;
    root.classList.add('hatex');
    root.innerHTML = parse(source, options);
    return enhance(root, options);
  }

  function enhance(root, options) {
    const opts = Object.assign({}, DEFAULTS, options);
    root.classList.add('hatex');
    optionsOf.set(root, opts);
    if (opts.tikzErrors) root.setAttribute('data-hatex-tikz-errors', '');
    setupDecks(root);
    layout(root);
    if (hasDOM && document.fonts && document.fonts.ready) document.fonts.ready.then(() => layout(root));
    wrapCodeLines(root);
    if (opts.copyButtons) addCopyButtons(root);
    if (opts.zoom) makeZoomable(root);
    loadTikz(root, opts);
    return root;
  }

  const rootOf = (el) => el.closest('.hatex');
  const optsFor = (el) => optionsOf.get(rootOf(el)) || DEFAULTS;
  const reducedMotion = () => hasDOM && window.matchMedia &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const still = (el) => reducedMotion() || optsFor(el).animate === false;
  const esc = (s) => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);

  // ── Layout ──
  // Everything that depends on the rendered width: which wide items span
  // both columns, \resizebox fitting, and slide scaling. Runs again on
  // resize, when fonts arrive and when a TikZ picture lands.
  function layout(root) {
    if (!root || !hasDOM) return;
    requestAnimationFrame(() => {
      unpaginate(root);
      layoutNotes(root);
      paginate(root);
      columnize(root);
      fitDisplays(root);
      fitBoxesNow(root);
      root.querySelectorAll('.hatex-deck').forEach(fitDeck);
    });
  }

  // ── Interlinear notes (\jiazhu) ──
  // A note is set in two small lines inside one line of text: its box is as
  // long as half its characters. In vertical guji text a note that doesn't
  // fit where it stands continues at the top of the next column, as in old
  // books, instead of leaving a gap: it is split into pieces that each fit.
  const isMark = (n) => n.parentElement && n.parentElement.matches('.hatex-ju, .hatex-dou');
  function noteChars(el) {
    let n = 0;
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let t; (t = walker.nextNode());) if (!isMark(t)) n += [...t.data.replace(/\s/g, '')].length;
    return n;
  }
  const sizeNote = (j) => j.style.setProperty('--hx-jz', Math.max(1, Math.ceil(noteChars(j) / 2)));

  // The first `count` characters of a note move into a new piece before it.
  function splitNote(j, count) {
    const walker = document.createTreeWalker(j, NodeFilter.SHOW_TEXT);
    let seen = 0, end = null;
    for (let t; (t = walker.nextNode());) {
      if (isMark(t)) continue;
      const chars = [...t.data];
      for (let i = 0, off = 0; i < chars.length; off += chars[i].length, i++) {
        if (/\s/.test(chars[i])) continue;
        if (++seen === count) { end = { node: t, offset: off + chars[i].length }; break; }
      }
      if (end) break;
    }
    if (!end) return null;
    const range = document.createRange();
    range.setStart(j, 0);
    range.setEnd(end.node, end.offset);
    // A mark right after the cut belongs with the first piece.
    const next = end.node.nextSibling;
    if (end.offset === end.node.data.length && next && next.nodeType === 1 && next.matches('.hatex-ju, .hatex-dou')) range.setEndAfter(next);
    const piece = j.cloneNode(false);
    piece.appendChild(range.extractContents());
    j.before(piece);
    sizeNote(piece);
    sizeNote(j);
    return piece;
  }

  // ── Leaves (guji, vertical) ──
  // A vertical text wider than the page doesn't scroll sideways: it is cut
  // into leaves (頁) as wide as the page, stacked from top to bottom, the way
  // a thread-bound book turns a scroll into pages. Each cut falls between two
  // columns, never inside a note or beside a 句讀 mark. On the next layout
  // the leaves are joined again and cut for the new width.
  const LEAF = '.hatex-guji, .hatex-vertical';
  function unpaginate(root) {
    root.querySelectorAll('.hatex-leaves').forEach(wrap => {
      const [first, ...rest] = wrap.querySelectorAll(':scope > .hatex-guji, :scope > .hatex-vertical');
      rest.forEach(leaf => { joinInto(first, leaf); leaf.remove(); });
      if (first) { first.normalize(); first.style.width = ''; }
      wrap.classList.remove('hatex-leaves');
    });
  }
  // Moves b's content to the end of a, gluing back elements a cut split.
  function joinInto(a, b) {
    while (b.firstChild) {
      const n = b.firstChild, last = a.lastChild;
      if (n.nodeType === 1 && n.hasAttribute('data-hx-cont') && last && last.nodeType === 1 && last.tagName === n.tagName) {
        joinInto(last, n);
        n.remove();
      } else a.appendChild(n);
    }
  }
  function paginate(root) {
    root.querySelectorAll('.hatex-guji-wrap, .hatex-vertical-wrap').forEach(wrap => {
      let leaf = wrap.querySelector(LEAF);
      if (!leaf || !wrap.clientWidth) return;
      // guji leaves are sheets of --hx-guji-aspect (width to height; 4/3 by
      // default, a landscape page), set from right to left where the page
      // has room for more than one; plain vertical text uses leaves as wide
      // as the page.
      const cs = getComputedStyle(leaf);
      const frame = ['borderLeftWidth', 'borderRightWidth', 'paddingLeft', 'paddingRight'].reduce((n, k) => n + parseFloat(cs[k]), 0);
      const pitch = parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.9;
      let sheet = wrap.clientWidth;
      if (leaf.classList.contains('hatex-guji')) {
        // A whole number of columns, as near the aspect as the page allows,
        // so that no part-column is left ruled at the edge.
        let cols = Math.round((leaf.getBoundingClientRect().height * aspectOf(leaf) - frame) / pitch);
        while (cols > 1 && cols * pitch + frame > wrap.clientWidth) cols--;
        sheet = Math.max(1, cols) * pitch + frame;
      }
      const leaves = [leaf];
      for (let guard = 0; guard < 400 && leaf.getBoundingClientRect().width > sheet + 1; guard++) {
        wrap.classList.add('hatex-leaves');
        const next = cutLeaf(leaf, sheet);
        if (!next) break;
        leaves.push(leaf = next);
      }
      // Every leaf has the frame of a full one, as in a book: the last is
      // not narrower, its text just ends, and the ruled columns after it
      // stay empty.
      // The width set is the content's: the frame's border and padding come on top.
      if (leaves.length > 1) leaves.forEach(l => { l.style.width = (sheet - frame) + 'px'; });
    });
  }
  // --hx-guji-aspect as a number: "4/3", "1.414" or "3 / 4".
  function aspectOf(el) {
    const v = getComputedStyle(el).getPropertyValue('--hx-guji-aspect').trim();
    const m = /^([\d.]+)\s*(?:\/\s*([\d.]+))?$/.exec(v);
    const a = m ? parseFloat(m[1]) / (m[2] ? parseFloat(m[2]) : 1) : NaN;
    return a > 0 ? a : 4 / 3;
  }

  // Cuts leaf after as many columns as fit in `width`; returns the new leaf.
  function cutLeaf(leaf, width) {
    const cs = getComputedStyle(leaf);
    const box = leaf.getBoundingClientRect();
    const right = box.right - parseFloat(cs.borderRightWidth) - parseFloat(cs.paddingRight);
    const extra = box.width - (box.right - box.left) + parseFloat(cs.borderLeftWidth) + parseFloat(cs.paddingLeft) +
      parseFloat(cs.borderRightWidth) + parseFloat(cs.paddingRight);
    const pitch = parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.9;
    const cols = Math.max(1, Math.floor((width - extra + 1) / pitch));
    const limit = right - cols * pitch + pitch / 2; // a unit whose right edge is left of this starts column cols + 1
    // Units: a note, or a character outside notes and marks.
    const walker = document.createTreeWalker(leaf, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT, {
      acceptNode: (n) => n.nodeType === 1
        ? (n.matches('.hatex-jiazhu') ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP)
        : (n.parentElement.closest('.hatex-jiazhu, .hatex-ju, .hatex-dou') ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
    });
    const range = document.createRange();
    let at = null;
    for (let n; !at && (n = walker.nextNode());) {
      if (n.nodeType === 1) {
        const r = n.getBoundingClientRect();
        if (r.width && r.right < limit) { range.setStartBefore(n); at = true; }
        continue;
      }
      const chars = [...n.data];
      for (let i = 0, off = 0; i < chars.length; off += chars[i].length, i++) {
        if (/\s/.test(chars[i])) continue;
        const cr = document.createRange();
        cr.setStart(n, off); cr.setEnd(n, off + chars[i].length);
        const r = cr.getBoundingClientRect();
        if (r.width && r.right < limit) { range.setStart(n, off); at = true; break; }
      }
    }
    if (!at) return null;
    range.setEndAfter(leaf.lastChild);
    const frag = range.extractContents();
    // Elements cut in two are marked on the new side, to be glued back later.
    for (let e = frag.firstElementChild; e && e === e.parentNode.firstChild; e = e.firstElementChild) e.setAttribute('data-hx-cont', '');
    const next = leaf.cloneNode(false);
    next.appendChild(frag);
    leaf.after(next);
    return next;
  }

  function layoutNotes(root) {
    root.querySelectorAll('.hatex-jiazhu').forEach(j => {
      // Put back pieces from an earlier layout, then size.
      if (j.dataset.jz) {
        const id = j.dataset.jz;
        let next = j.nextElementSibling;
        while (next && next.dataset && next.dataset.jz === id) { j.append(...next.childNodes); const n2 = next.nextElementSibling; next.remove(); next = n2; }
      }
      sizeNote(j);
    });
    root.querySelectorAll('.hatex-guji').forEach(g => {
      const cs = getComputedStyle(g);
      const box = g.getBoundingClientRect();
      const bottom = box.bottom - parseFloat(cs.borderBottomWidth) - parseFloat(cs.paddingBottom);
      const top = box.top + parseFloat(cs.borderTopWidth) + parseFloat(cs.paddingTop);
      const pitch = parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.9;
      let id = 0;
      for (const j of [...g.querySelectorAll('.hatex-jiazhu')]) {
        j.dataset.jz = ++id;
        let cur = j;
        for (let guard = 0; guard < 20; guard++) {
          const r = cur.getBoundingClientRect();
          const half = parseFloat(getComputedStyle(cur).fontSize);
          // A zero-size probe marks where the text before the note ends; if
          // that is in the previous column, the note should start there.
          const probe = document.createElement('span');
          cur.before(probe);
          const pen = probe.getBoundingClientRect();
          probe.remove();
          const wrapped = pen.right > r.right + pitch / 2 && bottom - pen.bottom >= half;
          const avail = wrapped ? bottom - pen.bottom : bottom - r.top;
          if (!wrapped && r.bottom <= bottom + 1) break; // fits where it is
          // Cut, then check the piece really landed where it should (in the
          // gap, or down to the foot of this column); if not, cut shorter.
          let placed = false;
          for (let perLine = Math.floor(avail / half); perLine >= 1 && !placed; perLine--) {
            const piece = splitNote(cur, perLine * 2);
            if (!piece) break;
            const pr = piece.getBoundingClientRect();
            placed = pr.bottom <= bottom + 1 && (wrapped ? Math.abs(pr.right - pen.right) < pitch / 2 : Math.abs(pr.right - r.right) < pitch / 2);
            if (placed) piece.dataset.jz = id;
            else { cur.prepend(...piece.childNodes); piece.remove(); sizeNote(cur); }
          }
          if (!placed) break;
        }
      }
    });
  }

  // ── Columns ──
  // Two-column documents and multicols. CSS multi-column layout misplaces
  // KaTeX's inline maths in Safari, so the runtime lays the columns out
  // itself: the flow is cut into chunks at every full-width item (section
  // headings, the abstract, figure* and table*), and each chunk is shared
  // out over side-by-side columns of about equal height. Everything else
  // stays in its column, as in LaTeX: an equation too wide for it is scaled
  // down to fit. A reader only ever goes down one short column and up to
  // the next. Below a minimum width it stays one column.
  function columnize(root) {
    root.querySelectorAll('.hatex-cols-flow').forEach(flow => {
      const box = flow.parentElement;
      const doc = box.classList.contains('hatex-twocolumn');
      flow.querySelectorAll(':scope > .hatex-cols-chunk').forEach(chunk => {
        chunk.querySelectorAll(':scope > .hatex-col').forEach(c => c.replaceWith(...c.childNodes));
        chunk.replaceWith(...chunk.childNodes);
      });
      const n = doc ? 2 : parseInt(getComputedStyle(box).getPropertyValue('--hx-cols'), 10) || 2;
      const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
      const gap = (doc ? 2.4 : 2) * rem;
      if (n < 2 || flow.clientWidth < (doc ? 50 : 32) * rem) return;

      const chunks = [];
      let chunk = null;
      [...flow.childNodes].forEach(node => {
        if (node.nodeType === 1 && node.matches('h2, .latex-abstract, .hatex-span, .hatex-cols')) {
          chunk = null;
          return;
        }
        if (!chunk) {
          if (node.nodeType !== 1 && !node.textContent.trim()) return;
          chunk = document.createElement('div');
          chunk.className = 'hatex-cols-chunk';
          node.before(chunk);
          chunks.push(chunk);
        }
        chunk.appendChild(node);
      });
      chunks.forEach(c => balance(c, n, gap));
    });
  }

  // Share a chunk's content out over n side-by-side columns of about equal
  // height. A column can break before any block; inside a theorem, proof,
  // quote, list, bibliography or footnotes before any of its paragraphs or
  // items; and inside a
  // paragraph just before or after a displayed equation. The break closest
  // to an even share wins; a \columnbreak forces it, and a heading never
  // ends a column.
  function balance(chunk, n, gap) {
    const nodes = [...chunk.childNodes];
    const cols = [];
    for (let i = 0; i < n; i++) {
      const c = document.createElement('div');
      c.className = 'hatex-col';
      cols.push(c);
    }
    chunk.style.gap = gap + 'px';
    chunk.append(...cols);
    cols[0].append(...nodes);
    fitDisplays(cols[0]); // heights as they will be
    for (let c = 0; c < n - 1; c++) {
      const from = cols[c];
      const forced = from.querySelector(':scope > .hatex-colbreak');
      let node = forced ? forced.nextSibling : null;
      if (!forced) {
        const target = from.scrollHeight / (n - c);
        let best = null;
        for (const p of breakPoints(from)) {
          if (!best || Math.abs(p.y - target) < Math.abs(best.y - target)) best = p;
        }
        node = best && best.node;
      }
      if (!node) continue;
      node = splitUpTo(node, from);
      const move = [];
      for (let k = node; k; k = k.nextSibling) move.push(k);
      cols[c + 1].append(...move);
    }
  }

  // Candidate places to start the next column, with their height in the
  // column: [{ node, y }], where the column would start at `node`.
  function breakPoints(col) {
    const out = [];
    const total = col.scrollHeight;
    const add = (node, y) => {
      if (!node || y <= 0 || y >= total) return;
      const prev = node.previousElementSibling;
      if (prev && /^H[2-6]$/.test(prev.tagName)) return; // a heading never ends a column
      out.push({ node, y });
    };
    const walk = (el, depth) => {
      [...el.children].forEach((k, i) => {
        if (getComputedStyle(k).display.startsWith('inline')) return; // never inside a line
        if (i > 0 || el === col) add(k, k.offsetTop);
        if (depth > 3) return;
        if (k.matches('div.latex-theorem, blockquote, ul, ol, li, div.latex-center, div.latex-bib, div.latex-footnotes')) walk(k, depth + 1);
        else if (k.tagName === 'P') {
          k.querySelectorAll(':scope > .katex-display').forEach(d => {
            const prev = d.previousElementSibling;
            const start = prev && prev.classList.contains('latex-anchor') ? prev : d;
            if (start.previousSibling) add(start, d.offsetTop);
            if (d.nextSibling && d.nextSibling.textContent.trim()) add(d.nextSibling, d.offsetTop + d.offsetHeight);
          });
        }
      });
    };
    walk(col, 0);
    return out;
  }

  // Make `node` start a top-level block of `col` by splitting each element
  // between them: everything from `node` on moves into a copy of its parent.
  function splitUpTo(node, col) {
    while (node.parentElement && node.parentElement !== col) {
      const parent = node.parentElement;
      const rest = parent.cloneNode(false);
      rest.removeAttribute('id');
      rest.removeAttribute('data-line');
      rest.classList.add('hatex-split-after');
      if (parent.tagName === 'OL') {
        const before = [...parent.children].indexOf(node);
        rest.setAttribute('start', (parseInt(parent.getAttribute('start'), 10) || 1) + before);
      }
      for (let k = node; k;) { const next = k.nextSibling; rest.appendChild(k); k = next; }
      parent.classList.add('hatex-split-before');
      parent.after(rest);
      node = rest;
    }
    return node;
  }

  // KaTeX centres a formula across the full width and pins its number to
  // the right edge, so a numbered equation needs the number's width (and a
  // gap) clear on both sides of the formula.
  function displayWidth(d) {
    const html = d.querySelector('.katex-html');
    if (!html) return 0;
    let formula = 0, tag = 0;
    for (const part of html.children) {
      const w = part.getBoundingClientRect().width;
      if (part.classList.contains('tag')) tag = w; else formula += w;
    }
    return formula + (tag ? 2 * (tag + 20) : 0);
  }

  // ── \resizebox{\linewidth}{!}{...} ──
  // Scale the content down to the available width (not below 55%, after
  // which it scrolls instead).
  // A display equation too wide for its line (a column, or the page on a
  // narrow screen) is scaled down until it fits, number included. It never
  // scrolls: a typeset page has no scrollbars.
  function fitDisplays(root) {
    root.querySelectorAll('.katex-display').forEach(d => {
      d.style.zoom = '';
      // Both on screen, so a scaled slide or column measures alike.
      const need = displayWidth(d), room = d.getBoundingClientRect().width;
      if (need > room && room > 0) d.style.zoom = (Math.floor(room / need * 1000) / 1000).toString();
    });
  }

  function fitBoxesNow(root) {
    root.querySelectorAll('.latex-fit').forEach(box => {
      const inner = box.firstElementChild;
      if (!inner) return;
      inner.style.zoom = '';
      const avail = box.clientWidth, need = inner.scrollWidth;
      if (avail > 0 && need > avail) inner.style.zoom = Math.max(0.55, avail / need).toFixed(3);
    });
  }

  // ── Slides ──
  // A deck is a column of slide frames. Each slide is laid out at a fixed
  // design size (beamer's, e.g. 960x540 for 16:9, 768x576 for 4:3) and
  // scaled to its frame, so it looks the same at any width; content taller
  // than a slide is shrunk to fit. "Present" shows one slide at a time.
  function setupDecks(root) {
    const opts = optionsOf.get(root) || DEFAULTS;
    root.querySelectorAll('.hatex-deck:not([data-ready])').forEach(deck => {
      deck.dataset.ready = '1';
      const W = +deck.dataset.w, H = +deck.dataset.h;
      deck.querySelectorAll('.hatex-slide').forEach(s => { s.style.width = W + 'px'; s.style.height = H + 'px'; });
      const frames = [...deck.querySelectorAll('.hatex-slide-frame')];
      if (opts.deckBar) {
        const bar = document.createElement('div');
        bar.className = 'hatex-deck-bar';
        bar.innerHTML = `<span>${frames.length} slides · double-click one to present from it</span>` +
          '<button type="button" class="hatex-present">Present</button>';
        deck.prepend(bar);
        bar.querySelector('button').addEventListener('click', () => present(deck, 0));
      }
      frames.forEach((f, i) => f.addEventListener('dblclick', () => { if (!deck.classList.contains('hatex-presenting')) present(deck, i); }));
      if (window.ResizeObserver) new ResizeObserver(() => requestAnimationFrame(() => fitDeck(deck))).observe(deck);
    });
  }

  // A slide is never taller than the space it's seen in (the scrolling pane
  // around it, or the window), so a whole slide is always on screen.
  function viewHeight(el) {
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const oy = getComputedStyle(p).overflowY;
      if ((oy === 'auto' || oy === 'scroll') && p.clientHeight > 0) return p.clientHeight;
    }
    return window.innerHeight;
  }

  function fitDeck(deck) {
    const W = +deck.dataset.w, H = +deck.dataset.h;
    const presenting = deck.classList.contains('hatex-presenting');
    const bar = deck.querySelector('.hatex-deck-bar');
    const maxW = Math.max(240, (viewHeight(deck) - (bar ? bar.offsetHeight : 0) - 40) * W / H);
    deck.querySelectorAll('.hatex-slide-frame').forEach(frame => {
      frame.style.maxWidth = presenting ? '' : Math.round(maxW) + 'px';
      if (!frame.offsetParent && !presenting) return;
      const slide = frame.firstElementChild;
      slide.style.transform = `scale(${frame.clientWidth / W})`;
      const body = slide.querySelector('.hatex-slide-body'), content = body && body.firstElementChild;
      if (!content) return;
      content.style.zoom = '';
      // Text rewraps as it shrinks, so the height at one zoom does not predict
      // the next: search for the largest zoom that fits, down to 0.5.
      const room = body.clientHeight;
      if (!(content.scrollHeight > room + 1)) return;
      let lo = 0.5, hi = 1;
      for (let k = 0; k < 7; k++) {
        const z = Math.floor((lo + hi) * 500) / 1000;
        content.style.zoom = z;
        if (content.scrollHeight * z <= room + 1) lo = z; else hi = z;
      }
      content.style.zoom = lo;
    });
  }

  function present(deck, start) {
    const frames = [...deck.querySelectorAll('.hatex-slide-frame')];
    let i = Math.max(0, Math.min(frames.length - 1, start));
    const show = () => {
      frames.forEach((f, k) => f.classList.toggle('current', k === i));
      fitDeck(deck);
    };
    const go = (d) => { i = Math.max(0, Math.min(frames.length - 1, i + d)); show(); };
    const onKey = (e) => {
      if (['ArrowRight', 'ArrowDown', 'PageDown', ' ', 'Enter'].includes(e.key)) { e.preventDefault(); go(1); }
      else if (['ArrowLeft', 'ArrowUp', 'PageUp', 'Backspace'].includes(e.key)) { e.preventDefault(); go(-1); }
      else if (e.key === 'Home') { i = 0; show(); }
      else if (e.key === 'End') { i = frames.length - 1; show(); }
      else if (e.key === 'Escape') stop();
    };
    const onClick = (e) => {
      if (e.target.closest('a, button')) return;
      go(e.clientX < window.innerWidth / 3 ? -1 : 1);
    };
    const onFs = () => { if (!document.fullscreenElement) stop(); };
    // The double-click that started presenting selected a word; don't show it.
    if (window.getSelection) window.getSelection().removeAllRanges();
    function stop() {
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('fullscreenchange', onFs);
      deck.removeEventListener('click', onClick);
      deck.classList.remove('hatex-presenting');
      frames.forEach(f => f.classList.remove('current'));
      if (document.fullscreenElement === deck && document.exitFullscreen) document.exitFullscreen().catch(() => {});
      requestAnimationFrame(() => { fitDeck(deck); frames[i].scrollIntoView({ block: 'center' }); });
    }
    deck.classList.add('hatex-presenting');
    show();
    document.addEventListener('keydown', onKey);
    deck.addEventListener('click', onClick);
    if (deck.requestFullscreen) {
      deck.requestFullscreen().then(() => {
        document.addEventListener('fullscreenchange', onFs);
        fitDeck(deck);
      }).catch(() => {});
    }
  }

  // ── In-document links ──
  // \ref, \eqref, \cite and footnotes scroll to their target without touching
  // the URL, then flash it.
  function followLink(e) {
    const a = e.target.closest('.hatex a[href^="#tex"]');
    if (!a) return;
    const root = rootOf(a);
    let target = root.querySelector('#' + CSS.escape(a.getAttribute('href').slice(1)));
    if (!target) return;
    e.preventDefault();
    // Equation anchors are empty markers: flash the equation that follows.
    if (target.classList.contains('latex-anchor')) {
      const eq = target.nextElementSibling;
      if (eq && eq.classList.contains('katex-display')) target = eq;
    }
    if (still(a)) {
      target.scrollIntoView({ block: 'center' });
      return;
    }
    target.scrollIntoView({ behavior: 'smooth', block: 'center' });
    target.classList.remove('latex-flash');
    void target.offsetWidth;
    target.classList.add('latex-flash');
  }

  // ── Code blocks ──
  // ── Code lines ──
  // Long code lines wrap (see hatex.css). So that a wrapped part isn't taken
  // for a line of its own, each line becomes a block with a hanging indent:
  // its continuation sits under the line's own indentation, one step in.
  // The newline stays at the end of each line, so copying is unchanged.
  // Prism's spans can run across lines (a long string or comment); they are
  // closed at the end of each line and opened again on the next.
  function wrapCodeLines(root) {
    root.querySelectorAll('pre > code:not([data-hatex-lines])').forEach(code => {
      code.setAttribute('data-hatex-lines', '');
      const parts = code.innerHTML.match(/<[^>]*>|[^<]+/g) || [];
      const lines = [];
      let open = [], line = '';
      const finish = () => { lines.push(line + '</span>'.repeat(open.length)); line = open.join(''); };
      for (const part of parts) {
        if (part[0] === '<') {
          if (part[1] === '/') open.pop(); else if (!part.endsWith('/>')) open.push(part);
          line += part;
          continue;
        }
        const pieces = part.split('\n');
        pieces.forEach((piece, k) => {
          if (k > 0) { line += '\n'; finish(); }
          line += piece;
        });
      }
      if (line.replace(/<[^>]*>/g, '')) finish();
      code.innerHTML = lines.map(html => {
        const lead = /^[ \t]*/.exec(html.replace(/<[^>]*>/g, ''))[0];
        const indent = [...lead].reduce((n, c) => n + (c === '\t' ? 8 - n % 8 : 1), 0);
        return `<span class="hatex-code-line" style="--hx-indent:${indent}">${html}</span>`;
      }).join('');
    });
  }

  function addCopyButtons(root) {
    root.querySelectorAll('pre').forEach(pre => {
      if (pre.querySelector('.hatex-copy')) return;
      const btn = document.createElement('button');
      btn.className = 'hatex-copy';
      btn.type = 'button';
      btn.textContent = 'copy';
      btn.addEventListener('click', async () => {
        const code = pre.querySelector('code') || pre;
        try { await navigator.clipboard.writeText(code.textContent); btn.textContent = 'copied'; }
        catch (_) { btn.textContent = 'press ⌘C'; }
        setTimeout(() => { btn.textContent = 'copy'; }, 1400);
      });
      pre.appendChild(btn);
    });
  }

  // ── Click to zoom ──
  // TikZ pictures arrive after the rest, so this also runs when one lands.
  function makeZoomable(scope) {
    scope.querySelectorAll('img, .latex-tikz svg').forEach(el => {
      if (el.dataset.zoom) return;
      el.dataset.zoom = '1';
      el.classList.add('hatex-zoomable');
      el.addEventListener('click', () => openZoom(el));
    });
  }

  function openZoom(el) {
    const overlay = document.createElement('div');
    overlay.className = 'hatex-zoom';
    const instant = still(el);
    if (instant) overlay.style.transition = 'none';
    // The overlay sits outside .hatex, so it borrows the page's paper colour.
    const paper = getComputedStyle(el).getPropertyValue('--hx-paper').trim();
    if (paper) overlay.style.setProperty('--hx-paper', paper);
    const copy = el.cloneNode(true);
    copy.classList.remove('hatex-zoomable');
    copy.removeAttribute('style');
    overlay.appendChild(copy);
    document.body.appendChild(overlay);
    requestAnimationFrame(() => overlay.classList.add('open'));
    const close = () => {
      overlay.classList.remove('open');
      document.removeEventListener('keydown', onKey);
      setTimeout(() => overlay.remove(), instant ? 0 : 200);
    };
    const onKey = (e) => { if (e.key === 'Escape') close(); };
    overlay.addEventListener('click', close);
    document.addEventListener('keydown', onKey);
  }

  // ── TikZ ──
  // Each picture is <div class="latex-tikz" data-tikz-hash="…"> holding its
  // code in <script type="text/x-tikz">. A pre-rendered <hash>.svg is used
  // when there is one; otherwise TikZJax (real TeX in WebAssembly) compiles it.
  const tikzMissing = new Set(); // SVG URLs known not to exist
  const tikzFetched = new Map(); // SVG URL → its text, so a re-render puts it back without a flash
  const tikzCompiled = new Map(); // hash → SVG compiled in this session, so a re-render doesn't compile again
  const loaded = { fonts: false, script: false };

  // TikZJax's Computer Modern fonts claim an ascent of 0.1em (hhea), where
  // the glyphs reach 0.75em. Browsers that size text by those numbers (Chrome
  // and Safari on macOS) then think a label is a thin strip at its baseline
  // and may leave the top of it unpainted, e.g. half a word after going full
  // screen. So the faces are declared again with ascent-override and
  // descent-override (Chrome, Firefox); the transparent stroke on TikZ text
  // in hatex.css covers browsers without them (Safari).
  function loadTikzFonts(base) {
    if (loaded.fonts) return;
    loaded.fonts = true;
    const link = () => {
      const css = document.createElement('link');
      css.rel = 'stylesheet';
      css.href = base + 'fonts.css';
      document.head.appendChild(css);
    };
    if (typeof fetch !== 'function') { link(); return; }
    const from = new URL(base + 'fonts.css', document.baseURI);
    fetch(from).then(r => r.ok ? r.text() : Promise.reject(new Error(r.status))).then(text => {
      const style = document.createElement('style');
      style.dataset.hatexTikzFonts = '';
      style.textContent = fixTikzFontFaces(text, from);
      document.head.appendChild(style);
    }).catch(link);
  }
  function fixTikzFontFaces(css, from) {
    return css
      .replace(/url\((['"]?)([^'")]+)\1\)/g, (m, q, u) => `url("${new URL(u, from).href}")`)
      .replace(/@font-face\s*\{/g, '@font-face { ascent-override: 75%; descent-override: 25%; line-gap-override: 0%;');
  }
  function loadTikzJaxScript(base) {
    loadTikzFonts(base);
    if (loaded.script) return;
    loaded.script = true;
    const js = document.createElement('script');
    js.src = base + 'tikzjax.js';
    document.head.appendChild(js);
  }

  // Put a picture on screen. TikZJax's viewBox ends exactly at the outline of
  // the drawing, cutting off the outer half of every line along its edges,
  // and TeX's default 0.4pt line comes out at about 0.64 CSS px here: a
  // horizontal edge that falls between two pixel rows all but disappears.
  // So on screen the viewBox gets 1pt of room on each side and every line
  // is drawn 0.2pt heavier (text is stroke="none" and stays as it is).
  // Saved SVG files are left exactly as TeX made them.
  function showTikzSvg(svg) {
    if (!svg || svg.hasAttribute('data-hatex-shown')) return;
    svg.setAttribute('data-hatex-shown', '');
    const vb = svg.viewBox && svg.viewBox.baseVal;
    if (vb && vb.width) {
      const pad = 1;
      svg.setAttribute('viewBox', [vb.x - pad, vb.y - pad, vb.width + 2 * pad, vb.height + 2 * pad].join(' '));
      ['width', 'height'].forEach(dim => {
        const v = svg.getAttribute(dim), n = parseFloat(v);
        if (n) svg.setAttribute(dim, (n + 2 * pad) + v.replace(/^[\d.]+/, ''));
      });
    }
    svg.querySelectorAll('[stroke-width]').forEach(el => {
      const w = parseFloat(el.getAttribute('stroke-width'));
      if (w >= 0) el.setAttribute('stroke-width', +(w + 0.2).toFixed(4));
    });
    scaleTikzSvg(svg);
  }

  // TeX sizes are in pt; show pictures 1.2× so their 10pt labels match the
  // body text (1.8× on a slide, whose text is larger).
  function scaleTikzSvg(svg) {
    const w = parseFloat(svg && svg.getAttribute('width'));
    if (!w) return;
    const k = svg.closest('.hatex-slide') ? 1.8 : 1.2;
    svg.style.width = (w * 4 / 3 * k).toFixed(1) + 'px';
    svg.style.height = 'auto';
    // Its width can change which items span columns or how a slide fits.
    layout(svg.closest('.hatex'));
  }

  async function prerenderedTikz(url) {
    if (tikzMissing.has(url)) return null;
    try {
      const resp = await fetch(url);
      const text = resp.ok ? await resp.text() : '';
      if (text.trim().startsWith('<svg')) {
        tikzFetched.set(url, text);
        return text;
      }
    } catch (_) {}
    tikzMissing.add(url);
    return null;
  }

  function loadTikz(root, opts) {
    root.querySelectorAll('.latex-tikz[data-tikz-hash]:not([data-tikz-state])').forEach(async (box) => {
      box.dataset.tikzState = 'loading';
      const pending = box.querySelector('script[type="text/x-tikz"]');
      const hash = box.dataset.tikzHash;
      const url = opts.tikzSvgBase != null ? opts.tikzSvgBase + hash + '.svg' : null;
      // Pictures seen before in this session go in synchronously.
      const svg = tikzCompiled.get(hash) || (url && tikzFetched.get(url)) ||
        (url ? await prerenderedTikz(url) : null);
      if (!box.isConnected) return;
      if (svg) {
        loadTikzFonts(opts.tikzjaxBase);
        box.innerHTML = svg;
        showTikzSvg(box.querySelector('svg'));
        box.dataset.tikzState = 'static';
        if (opts.zoom) makeZoomable(box);
        return;
      }
      if (!opts.tikzLive || !pending) {
        box.dataset.tikzState = 'missing';
        return;
      }
      // A fresh <script type="text/tikz"> is what TikZJax's observer picks up.
      box.appendChild(Object.assign(document.createElement('div'), { className: 'latex-tikz-status' }));
      const live = document.createElement('script');
      live.type = 'text/tikz';
      [...pending.attributes].forEach(a => { if (a.name !== 'type') live.setAttribute(a.name, a.value); });
      if (opts.tikzErrors) { live.setAttribute('data-show-console', 'true'); watchTikzConsole(); }
      live.textContent = pending.textContent;
      pending.replaceWith(live);
      box.dataset.tikzState = 'live';
      loadTikzJaxScript(opts.tikzjaxBase);
      updateTikzProgress();
    });
  }

  // TikZJax compiles one picture at a time and only on a reader's first
  // visit, so say how far along it is instead of showing bare spinners.
  function updateTikzProgress() {
    const boxes = [...document.querySelectorAll('.hatex .latex-tikz[data-tikz-state="live"]')];
    const done = document.querySelectorAll('.hatex .latex-tikz[data-tikz-state="compiled"]').length;
    const total = boxes.length + done;
    boxes.forEach((box, i) => {
      const label = box.querySelector('.latex-tikz-status');
      if (!label) return;
      label.textContent = total > 1
        ? `Compiling with TeX… ${done + 1} of ${total}${i ? ' (queued)' : ''}`
        : 'Compiling with TeX… (first time only)';
    });
  }

  function tikzFinished(e) {
    // Only pictures HaTeX rendered: a page may compile TikZ of its own.
    const box = e.target.closest && e.target.closest('.hatex .latex-tikz[data-tikz-hash]');
    if (!box) return;
    const hash = box.dataset.tikzHash;
    const svg = svgFile(e.target);
    tikzCompiled.set(hash, svg);
    // A re-render may have replaced this box while TeX was busy; its
    // successor, still waiting in the queue, takes the result now.
    const boxes = [...document.querySelectorAll(`.hatex .latex-tikz[data-tikz-hash="${hash}"][data-tikz-state="live"]`)];
    if (box.isConnected) {
      box.dataset.tikzState = 'compiled';
      delete box.dataset.tikzError;
      const label = box.querySelector('.latex-tikz-status');
      if (label) label.remove();
      showTikzSvg(e.target);
      if (optsFor(box).zoom) makeZoomable(box);
    }
    boxes.filter(b => b !== box).forEach(b => {
      b.innerHTML = svg;
      showTikzSvg(b.querySelector('svg'));
      b.dataset.tikzState = 'compiled';
      if (optsFor(b).zoom) makeZoomable(b);
    });
    updateTikzProgress();
    [...new Set([box, ...boxes])].filter(b => b.isConnected).forEach(b =>
      b.dispatchEvent(new CustomEvent('hatex:tikz', { bubbles: true, detail: { hash, svg } })));
  }

  // TeX prints its log to the console (data-show-console); pictures compile
  // one at a time, so a "!" line belongs to the picture still waiting.
  let consoleWatched = false;
  function watchTikzConsole() {
    if (consoleWatched) return;
    consoleWatched = true;
    ['log', 'error', 'warn'].forEach(kind => {
      const orig = console[kind].bind(console);
      console[kind] = (...args) => {
        try { noteTikzLog(args.map(a => (a && a.stack) || String(a)).join(' ')); } catch (_) {}
        orig(...args);
      };
    });
  }
  function noteTikzLog(line) {
    const failed = /^!\s?(.+)/m.exec(line);
    const crashed = line.includes('Could not find file input.dvi');
    if (!failed && !crashed) return;
    const box = document.querySelector('.hatex[data-hatex-tikz-errors] .latex-tikz[data-tikz-state="live"]');
    if (!box || box.dataset.tikzError) return;
    const message = failed ? failed[1].trim() : 'TeX could not produce the picture';
    // TeX stops at the first "!" error, so the picture will not appear.
    box.dataset.tikzError = message;
    box.dataset.tikzState = 'failed';
    box.innerHTML = `<div class="latex-tikz-error">TikZ: ${esc(message)}</div>`;
    updateTikzProgress();
    box.dispatchEvent(new CustomEvent('hatex:tikz-error', {
      bubbles: true, detail: { hash: box.dataset.tikzHash, message },
    }));
  }

  // The SVG file to save as <hash>.svg so the next visit skips compiling.
  function svgFile(svg) {
    const copy = svg.cloneNode(true);
    copy.removeAttribute('style');
    copy.removeAttribute('data-zoom');
    copy.removeAttribute('data-hatex-shown');
    copy.classList.remove('hatex-zoomable');
    if (!copy.getAttribute('class')) copy.removeAttribute('class');
    return copy.outerHTML + '\n';
  }

  // Pictures in `root` that were compiled live in this session, as the files
  // to put under tikzSvgBase: [{ hash, file: '<hash>.svg', svg }].
  function tikzSvgs(root) {
    const hashes = [...root.querySelectorAll('.latex-tikz[data-tikz-hash]')].map(box => box.dataset.tikzHash);
    return [...new Set(hashes)].filter(h => tikzCompiled.has(h))
      .map(hash => ({ hash, file: hash + '.svg', svg: tikzCompiled.get(hash) }));
  }

  // ── Checks ──
  // Structural problems in a source: [{ line, severity, message }]. The blog
  // front-matter checks are left out unless asked for.
  function lint(source, options) {
    if (!window.lintSource) return [];
    const all = window.lintSource(source);
    return options && options.frontMatter ? all : all.filter(p => !/front matter/i.test(p.message));
  }

  // Local image paths the source refers to: [{ path, line }].
  function images(source) {
    return window.referencedImages ? window.referencedImages(source) : [];
  }

  if (hasDOM) {
    document.addEventListener('click', followLink);
    document.addEventListener('tikzjax-load-finished', tikzFinished);
    let queued = false;
    window.addEventListener('resize', () => {
      if (queued) return;
      queued = true;
      requestAnimationFrame(() => {
        queued = false;
        document.querySelectorAll('.hatex').forEach(layout);
      });
    });
  }

  const HaTeX = {
    version: '1.11.2',
    use, parse, render, enhance, layout, lint, images, tikzSvgs,
    Bib: window.Bib,
  };
  window.HaTeX = HaTeX;
  if (typeof module === 'object' && module && module.exports) module.exports = HaTeX;
})();
}).call(this, typeof window !== 'undefined' ? window : globalThis);
