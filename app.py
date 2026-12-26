import fitz, re, json, tkinter as tk
from tkinter import ttk, filedialog, messagebox
from collections import Counter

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

class App:
    def __init__(self,root):
        self.r=root;root.title('Autos • PJe Offline');root.geometry('1250x800');root.configure(bg='#eeeae1'); self.doc=None;self.groups=[];self.g=None;self.pos=0;self.zoom=1.;self.photo=None
        bar=ttk.Frame(root,padding=10);bar.pack(fill='x');ttk.Button(bar,text='Abrir PDF',command=self.open).pack(side='left');self.status=ttk.Label(bar,text='Abra um PDF integral do PJe');self.status.pack(side='left',padx=15)
        split=ttk.Panedwindow(root,orient='horizontal');split.pack(fill='both',expand=True);left=ttk.Frame(split,padding=8);right=ttk.Frame(split,padding=8);split.add(left,weight=1);split.add(right,weight=3)
        self.q=tk.StringVar();e=ttk.Entry(left,textvariable=self.q);e.pack(fill='x');self.q.trace_add('write',lambda *_:self.populate());self.order=tk.StringVar(value='Ordem original');c=ttk.Combobox(left,textvariable=self.order,values=['Ordem original','Mais recentes primeiro'],state='readonly');c.pack(fill='x',pady=5);c.bind('<<ComboboxSelected>>',lambda _:self.populate())
        self.tree=ttk.Treeview(left,columns=('date','n'),show='tree headings',selectmode='browse');self.tree.heading('#0',text='Documento / ID');self.tree.heading('date',text='Data');self.tree.heading('n',text='Págs.');self.tree.column('#0',width=265);self.tree.column('date',width=95);self.tree.column('n',width=45);self.tree.pack(fill='both',expand=True);self.tree.bind('<<TreeviewSelect>>',self.select)
        nav=ttk.Frame(right);nav.pack(fill='x');self.title=ttk.Label(nav,text='',wraplength=650);self.title.pack(fill='x');controls=ttk.Frame(nav);controls.pack(fill='x',pady=6)
        for label,cmd in [('◀',lambda:self.move(-1)),('▶',lambda:self.move(1)),('−',lambda:self.scale(.8)),('+',lambda:self.scale(1.25)),('Copiar ID/pág.',self.copy),('Exportar peça',self.export)]:ttk.Button(controls,text=label,command=cmd).pack(side='left')
        self.pageno=tk.StringVar();en=ttk.Entry(controls,textvariable=self.pageno,width=6);en.pack(side='left',padx=5);en.bind('<Return>',self.jump);self.count=ttk.Label(controls);self.count.pack(side='left')
        area=ttk.Frame(right);area.pack(fill='both',expand=True);self.canvas=tk.Canvas(area,bg='#d8d5ce',highlightthickness=0);ys=ttk.Scrollbar(area,orient='vertical',command=self.canvas.yview);xs=ttk.Scrollbar(area,orient='horizontal',command=self.canvas.xview);self.canvas.configure(yscrollcommand=ys.set,xscrollcommand=xs.set);ys.pack(side='right',fill='y');xs.pack(side='bottom',fill='x');self.canvas.pack(fill='both',expand=True);self.canvas.bind('<MouseWheel>',lambda e:self.canvas.yview_scroll(-int(e.delta/120)*3,'units'))
    def open(self):
        path=filedialog.askopenfilename(filetypes=[('PDF','*.pdf')]);
        if not path:return
        try:
            doc=fitz.open(path);self.status.config(text='Indexando…');self.r.update_idletasks();groups,issues=index(doc)
            if self.doc:self.doc.close()
            self.doc=doc;self.groups=groups;self.g=None;self.status.config(text=f'{len(doc)} páginas • {len(groups)} blocos • {len(issues)} alertas de paginação');self.populate()
            if groups:self.tree.selection_set('0');self.select()
        except Exception as e:messagebox.showerror('Erro',str(e))
    def populate(self):
        self.tree.delete(*self.tree.get_children());q=self.q.get().casefold();items=list(enumerate(self.groups));
        if self.order.get()!='Ordem original':items.reverse()
        for i,g in items:
            if q in (g['id']+' '+g['name']+' '+g['date']).casefold():self.tree.insert('', 'end',iid=str(i),text=g['name']+' • '+g['id'],values=(g['date'][:10],len(g['pages'])))
    def select(self,*_):
        s=self.tree.selection();
        if s:self.g=self.groups[int(s[0])];self.pos=0;self.render()
    def render(self):
        if not self.g:return
        g=self.g;p=g['pages'][self.pos];page=self.doc[p];pix=page.get_pixmap(matrix=fitz.Matrix(self.zoom,self.zoom),alpha=False);self.photo=tk.PhotoImage(data=pix.tobytes('ppm'));self.canvas.delete('all');self.canvas.create_image(0,0,anchor='nw',image=self.photo);self.canvas.config(scrollregion=(0,0,pix.width,pix.height));self.canvas.yview_moveto(0);self.canvas.xview_moveto(0);self.title.config(text=f"{g['name']} | ID {g['id']} | {g['date']}");self.pageno.set(str(self.pos+1));self.count.config(text=f"/ {len(g['pages'])} • PDF {p+1}/{len(self.doc)}")
    def move(self,d):
        if self.g:self.pos=max(0,min(len(self.g['pages'])-1,self.pos+d));self.render()
    def jump(self,*_):
        try:self.move(int(self.pageno.get())-1-self.pos)
        except ValueError:pass
    def scale(self,d):self.zoom=max(.3,min(3,self.zoom*d));self.render()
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
