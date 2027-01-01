// Shows the assistant's replies with headings, bold and lists. It understands only that small part
// of markdown and builds every element with textContent, so a reply can never add HTML to the page.
window.AlcheFormat = (() => {
  'use strict';
  const BULLET = /^(\s*)[-*•]\s+(.*)$/;
  const NUMBER = /^(\s*)(\d{1,3})[.)]\s+(.*)$/;
  const HEADING = /^\s*#{1,6}\s+(.*?)\s*#*\s*$/;
  const RULE = /^\s*([-*_])(\s*\1){2,}\s*$/;

  function inline(parent, text) {
    text.split(/(\*\*[^*]+\*\*)/).forEach(part => {
      const bold = part.match(/^\*\*([^*]+)\*\*$/);
      if (bold) {
        const b = document.createElement('strong');
        b.textContent = bold[1];
        parent.appendChild(b);
      } else if (part) parent.appendChild(document.createTextNode(part));
    });
  }

  function render(root, text) {
    root.classList.add('rich');
    let lists = [];          // open lists, outermost first: { el, indent, type, li }
    let para = null;         // the paragraph being filled
    let blank = false;       // an empty line came just before
    const add = (tag, to) => (to || root).appendChild(document.createElement(tag));

    String(text || '').split(/\r?\n/).forEach(line => {
      if (!line.trim()) { para = null; blank = true; return; }
      const num = line.match(NUMBER), bul = num ? null : line.match(BULLET);
      const head = line.match(HEADING);
      if (RULE.test(line)) { lists = []; para = null; }
      else if (head) {
        lists = []; para = null;
        inline(add('h3'), head[1].replace(/\*\*/g, ''));
      } else if (num || bul) {
        para = null;
        const type = num ? 'ol' : 'ul';
        let indent = (num || bul)[1].replace(/\t/g, '    ').length;
        const last = lists[lists.length - 1];
        // The next "- " of a step whose first one was not indented either (see below).
        if (bul && last && last.type === 'ul' && last.indent === indent + 0.5 && !blank) indent += 0.5;
        while (lists.length && lists[lists.length - 1].indent > indent) lists.pop();
        let top = lists[lists.length - 1];
        if (top && top.indent === indent && top.type !== type) {
          // "- " lines right under "1." belong to that step; otherwise it is a new list.
          if (type === 'ol' || blank) { lists.pop(); top = lists[lists.length - 1]; }
        }
        if (!top || top.indent < indent || top.type !== type) {
          const el = add(type, top ? top.li : root);
          if (num && +num[2] !== 1) el.start = +num[2];
          top = { el, indent: top && top.indent === indent ? indent + 0.5 : indent, type };
          lists.push(top);
        }
        top.li = add('li', top.el);
        inline(top.li, num ? num[3] : bul[2]);
      } else if (lists.length && (!blank || /^\s{2,}/.test(line))) {
        const li = lists[lists.length - 1].li;     // a list item that goes on
        add('br', li);
        inline(li, line.trim());
      } else {
        lists = [];
        if (para) add('br', para); else para = add('p');
        inline(para, line.trim());
      }
      blank = false;
    });
  }
  return { render };
})();
