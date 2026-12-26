import fitz, re, tkinter as tk
from tkinter import ttk, filedialog, messagebox
from bisect import bisect_right
from datetime import datetime

def index(doc):
    groups=[]; dates={}; issues=[]
    for i,p in enumerate(doc):
        t=p.get_text(); h=re.findall(r'Documento\s+id\s+(\d+)\s*[-–]\s*([^\n]+)',t,re.I); f=re.findall(r'Num\.\s*(\d+)\s*[-–]\s*P[aá]g\.\s*(\d+)',t,re.I)
        if not groups or groups[-1]['id']=='Índice':
            for m in re.finditer(r'(\d{5,})\s*\n\s*(\d{1,4})\s*\n\s*(\d{2}/\d{2}/\d{4})\s*\n\s*(\d{2}:\d{2})',t): dates[m[1]+m[2]]=m[3]+' '+m[4]
        # Outer stamps are appended after embedded documents in this export.
        candidates=[x for x in h if x[0] in dates] or h
        ident,name=candidates[-1] if candidates else ('Índice','Capa e índice') if not f and (not groups or groups[-1]['id']=='Índice') else (f[-1][0],'Documento') if f else ('Não identificado','Revisão necessária')
        nums=[int(n) for k,n in f if k==ident]; num=nums[-1] if nums else None
        if not groups or groups[-1]['id']!=ident or (num==1 and groups[-1]['id']==ident):
            groups.append(dict(id=ident,name=name,date=dates.get(ident,''),pages=[],numbers=[]))
        g=groups[-1];g['pages'].append(i);g['numbers'].append(num)
        if ident not in ('Índice',) and (num!=len(g['pages'])): issues.append(i+1)
    return groups,issues

ORIGINAL = 'Ordem original do PDF'
REVERSED = 'Inverter ordem do PDF'
OLDEST = 'Mais antigos primeiro (data)'
NEWEST = 'Mais recentes primeiro (data)'


def ordered_groups(groups, order):
    fixed, pieces = [], []
    for item in enumerate(groups):
        (fixed if item[1]['id'] == 'Índice' else pieces).append(item)
    if order == REVERSED:
        pieces.reverse()
    elif order in (OLDEST, NEWEST):
        dated, undated = [], []
        for item in pieces:
            try:
                date = datetime.strptime(item[1]['date'], '%d/%m/%Y %H:%M')
            except ValueError:
                undated.append(item)
            else:
                dated.append((date, item))
        dated.sort(key=lambda pair: pair[0], reverse=order == NEWEST)
        pieces = [item for _, item in dated] + undated
    return fixed + pieces


class App:
    def __init__(self,root):
        self.r=root;root.title('Autos • PJe Offline');root.geometry('1250x800');root.configure(bg='#eeeae1'); self.doc=None;self.groups=[];self.g=None;self.pos=0;self.zoom=1.
        self.tops = []
        self.sizes = []
        self.tiles = {}
        self.layout_width = self.layout_height = 1
        self.refresh_job = None
        bar=ttk.Frame(root,padding=10);bar.pack(fill='x');ttk.Button(bar,text='Abrir PDF',command=self.open).pack(side='left');self.status=ttk.Label(bar,text='Abra um PDF integral do PJe');self.status.pack(side='left',padx=15)
        split=ttk.Panedwindow(root,orient='horizontal');split.pack(fill='both',expand=True);left=ttk.Frame(split,padding=8);right=ttk.Frame(split,padding=8);split.add(left,weight=1);split.add(right,weight=3)
        self.q=tk.StringVar();e=ttk.Entry(left,textvariable=self.q);e.pack(fill='x');self.q.trace_add('write',lambda *_:self.populate());self.order=tk.StringVar(value=ORIGINAL);c=ttk.Combobox(left,textvariable=self.order,values=[ORIGINAL,REVERSED,OLDEST,NEWEST],state='readonly');c.pack(fill='x',pady=5);c.bind('<<ComboboxSelected>>',lambda _:self.populate())
        self.tree=ttk.Treeview(left,columns=('date','n'),show='tree headings',selectmode='browse');self.tree.heading('#0',text='Documento / ID');self.tree.heading('date',text='Data');self.tree.heading('n',text='Págs.');self.tree.column('#0',width=265);self.tree.column('date',width=95);self.tree.column('n',width=45);self.tree.pack(fill='both',expand=True);self.tree.bind('<<TreeviewSelect>>',self.select)
        nav=ttk.Frame(right);nav.pack(fill='x');self.title=ttk.Label(nav,text='',wraplength=650);self.title.pack(fill='x');controls=ttk.Frame(nav);controls.pack(fill='x',pady=6)
        for label,cmd in [('◀',lambda:self.move(-1)),('▶',lambda:self.move(1)),('−',lambda:self.scale(.8)),('+',lambda:self.scale(1.25)),('Copiar ID/pág.',self.copy),('Exportar peça',self.export)]:ttk.Button(controls,text=label,command=cmd).pack(side='left')
        self.pageno=tk.StringVar();en=ttk.Entry(controls,textvariable=self.pageno,width=6);en.pack(side='left',padx=5);en.bind('<Return>',self.jump);self.count=ttk.Label(controls);self.count.pack(side='left')
        area = ttk.Frame(right)
        area.pack(fill='both', expand=True)
        self.canvas = tk.Canvas(area, bg='#d8d5ce', highlightthickness=0,
                                yscrollincrement=1)
        ys = ttk.Scrollbar(area, orient='vertical', command=self.canvas.yview)
        xs = ttk.Scrollbar(area, orient='horizontal', command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=lambda first, last: self.on_scroll(ys, first, last),
                              xscrollcommand=xs.set)
        ys.pack(side='right', fill='y')
        xs.pack(side='bottom', fill='x')
        self.canvas.pack(fill='both', expand=True)
        self.canvas.bind('<MouseWheel>', self.wheel)
        self.canvas.bind('<Configure>', self.resize)

    def wheel(self, event):
        pixels = round(-event.delta * 100 / 120)
        self.canvas.yview_scroll(pixels, 'units')
        return 'break'

    def on_scroll(self, scrollbar, first, last):
        scrollbar.set(first, last)
        self.schedule_refresh()

    def resize(self, _):
        self.set_scroll_region()
        self.schedule_refresh()

    def set_scroll_region(self):
        self.canvas.configure(scrollregion=(
            0, 0, max(self.canvas.winfo_width(), self.layout_width),
            self.scroll_height(),
        ))

    def scroll_height(self):
        if not self.tops:
            return self.layout_height
        return max(self.layout_height, self.tops[-1] - 12 + self.canvas.winfo_height())

    def open(self):
        path = filedialog.askopenfilename(filetypes=[('PDF', '*.pdf')])
        if not path:
            return
        previous_status = self.status.cget('text')
        doc = None
        try:
            doc = fitz.open(path)
            if not len(doc) or doc.needs_pass:
                raise ValueError('Selecione um PDF com páginas e sem senha.')
            self.status.config(text='Indexando…')
            self.r.update_idletasks()
            groups, issues = index(doc)
        except Exception as error:
            if doc is not None:
                doc.close()
            self.status.config(text=previous_status)
            messagebox.showerror('Erro', str(error))
            return
        if self.doc is not None:
            self.doc.close()
        self.doc = doc
        self.groups = groups
        self.g = None
        self.status.config(text=f'{len(doc)} páginas • {len(groups)} blocos • '
                                f'{len(issues)} alertas de paginação')
        if self.q.get():
            self.q.set('')
        else:
            self.populate()
        first = self.tree.get_children()[0]
        self.tree.selection_set(first)
        self.tree.see(first)
        self.select()

    def populate(self):
        self.tree.delete(*self.tree.get_children())
        query = self.q.get().casefold()
        for i, group in ordered_groups(self.groups, self.order.get()):
            searchable = ' '.join((group['id'], group['name'], group['date']))
            if query in searchable.casefold():
                self.tree.insert('', 'end', iid=str(i),
                                 text=group['name'] + ' • ' + group['id'],
                                 values=(group['date'][:10], len(group['pages'])))
                if group is self.g:
                    self.tree.selection_set(str(i))
                    self.tree.see(str(i))

    def select(self, *_):
        selected = self.tree.selection()
        if selected:
            group = self.groups[int(selected[0])]
            if group is not self.g:
                self.g = group
                self.build_layout(0)

    def build_layout(self, position):
        self.canvas.delete('all')
        self.tiles.clear()
        self.tops = []
        self.sizes = []
        top = 12
        for number in self.g['pages']:
            page = self.doc[number]
            bounds = (page.rect * fitz.Matrix(self.zoom, self.zoom)).irect
            self.tops.append(top)
            self.sizes.append((bounds.width, bounds.height))
            top += bounds.height + 16
        self.layout_width = max(width for width, _ in self.sizes) + 24
        # Reserve space below the last page so even a short final page can
        # be aligned with the reading position for a direct jump.
        self.layout_height = top
        self.set_scroll_region()
        self.canvas.xview_moveto(0)
        group = self.g
        self.title.config(text=f"{group['name']} | ID {group['id']} | {group['date']}")
        self.go_to(position)

    def go_to(self, position):
        position = max(0, min(len(self.tops) - 1, position))
        self.set_position(position)
        self.canvas.yview_moveto(max(0, self.tops[position] - 12) / self.scroll_height())
        self.schedule_refresh()

    def set_position(self, position):
        self.pos = position
        self.pageno.set(str(position + 1))
        pdf_page = self.g['pages'][position] + 1
        self.count.config(text=f"/ {len(self.tops)} • PDF {pdf_page}/{len(self.doc)}")

    def schedule_refresh(self):
        if self.g and self.refresh_job is None:
            self.refresh_job = self.r.after_idle(self.refresh_pages)

    def refresh_pages(self):
        self.refresh_job = None
        if not self.g or not self.tops:
            return
        top = max(0, self.canvas.canvasy(0))
        height = self.canvas.winfo_height()
        bottom = top + height
        # Follow the page at the reading line near the top of the viewport.
        position = max(0, bisect_right(self.tops, top + 13) - 1)
        if position != self.pos:
            self.set_position(position)

        first = max(0, bisect_right(self.tops, top - height / 2) - 1)
        last = bisect_right(self.tops, bottom + height / 2)
        for i in self.tiles.keys() - set(range(first, last)):
            item, _ = self.tiles.pop(i)
            self.canvas.delete(item)

        width = max(self.canvas.winfo_width(), self.layout_width)
        # Recalculate priorities after every render so a fast scroll does
        # not leave work queued for pages the reader has already passed.
        pending = sorted(range(first, last),
                         key=lambda i: (abs(i - position), i))
        for i, (item, _) in self.tiles.items():
            self.canvas.coords(item, (width - self.sizes[i][0]) / 2, self.tops[i])
        for i in pending:
            if i in self.tiles:
                continue
            x = (width - self.sizes[i][0]) / 2
            try:
                page = self.doc[self.g['pages'][i]]
                pixmap = page.get_pixmap(matrix=fitz.Matrix(self.zoom, self.zoom),
                                         alpha=False)
                photo = tk.PhotoImage(data=pixmap.tobytes('ppm'))
                item = self.canvas.create_image(x, self.tops[i], anchor='nw', image=photo)
            except (RuntimeError, ValueError, tk.TclError):
                photo = None
                item = self.canvas.create_text(width / 2, self.tops[i] + 20,
                                               text=f'Não foi possível exibir a página {i + 1}.')
            self.tiles[i] = item, photo
            self.refresh_job = self.r.after(1, self.refresh_pages)
            break

    def move(self, delta):
        if self.g:
            self.go_to(self.pos + delta)

    def jump(self, *_):
        if self.g:
            try:
                self.go_to(int(self.pageno.get()) - 1)
            except ValueError:
                self.pageno.set(str(self.pos + 1))

    def scale(self, factor):
        zoom = max(.3, min(3, self.zoom * factor))
        if zoom != self.zoom:
            self.zoom = zoom
            if self.g:
                self.build_layout(self.pos)

    def copy(self):
        if self.g:self.r.clipboard_clear();self.r.clipboard_append(f"ID {self.g['id']}, pág. {self.g['numbers'][self.pos] or self.pos+1}")
    def export(self):
        if not self.g:return
        path=filedialog.asksaveasfilename(defaultextension='.pdf',initialfile=self.g['id']+'.pdf');
        if path:
            try:
                out=fitz.open();out.insert_pdf(self.doc,from_page=self.g['pages'][0],to_page=self.g['pages'][-1]);out.save(path);out.close()
            except Exception as e:messagebox.showerror('Erro',str(e))
if __name__=='__main__':
    root=tk.Tk();App(root);root.mainloop()
