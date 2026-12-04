"""Compact vector plots for the public-data battery research edition."""

from html import escape
from math import ceil


PALETTE = ("#146d73", "#527a9d", "#d79457", "#97a8b6", "#ccd7db")
INK = "#253b49"
MUTED = "#526671"
GRID = "#dbe4e8"


def label(value, x, y, *, anchor="middle", size=13, color=INK, bold=False):
    return (f'<text x="{x}" y="{y}" text-anchor="{anchor}" fill="{color}" font-size="{size}"'
            f' font-weight="{700 if bold else 400}">{escape(str(value))}</text>')


def rect(x, y, w, h, color, radius=1):
    return f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{max(0,h):.2f}" fill="{color}" rx="{radius}"/>'


def path(x, y, a, b, color=GRID, width=1, dash=False):
    style = ' stroke-dasharray="5,4"' if dash else ""
    return f'<path d="M{x:.2f},{y:.2f} L{a:.2f},{b:.2f}" fill="none" stroke="{color}" stroke-width="{width}"{style}/>'


def canvas(parts, width=720, height=268):
    return f'<svg role="img" viewBox="0 0 {width} {height}">' + "".join(parts) + "</svg>"


def trend(categories, series, *, forecasts=False, limit=None):
    w, h, left, right, top, bottom = 720, 260, 58, 680, 26, 221
    ymax = limit or ceil(max(max(values) for values in series) * 1.12 / 50) * 50
    low = min(0, min(min(values) for values in series))
    xs = [left + i * (right-left)/(len(categories)-1) for i in range(len(categories))]
    y = lambda value: bottom - (value - low) * (bottom-top)/(ymax-low)
    out = []
    if forecasts:
        out.append(rect((xs[1]+xs[2])/2, top-6, right-(xs[1]+xs[2])/2+25, bottom-top+8, "#f5efe6"))
    for index in range(5):
        tick = low + (ymax-low)*index/4
        out += [path(left, y(tick), right, y(tick)), label(f"{tick:,.0f}", left-9, y(tick)+4, anchor="end", size=12, color=MUTED)]
    for x, item in zip(xs, categories, strict=True):
        out.append(label(item, x, bottom+24, size=13, color=MUTED))
    for index, values in enumerate(series):
        color = PALETTE[index]
        for j in range(1, len(values)):
            if forecasts and index and j == 1:
                continue
            out.append(path(xs[j-1], y(values[j-1]), xs[j], y(values[j]), color, 3, forecasts and j >= 2))
        for j, value in enumerate(values):
            if forecasts and index and j < 2:
                continue
            out.append(f'<circle cx="{xs[j]:.2f}" cy="{y(value):.2f}" r="4.5" fill="{color}"/>')
            if not forecasts or j < 2:
                out.append(label(f"{value:,.0f}", xs[j], y(value)-9, size=12, color=color, bold=True))
    if forecasts:
        for j in range(2, len(categories)):
            ordered = sorted((y(values[j]), values[j], PALETTE[i]) for i, values in enumerate(series))
            label_centers = [ordered[0][0]]
            for target_y, _, _ in ordered[1:]:
                label_centers.append(max(target_y, label_centers[-1] + 15))
            displacement = sum(placed - original[0] for placed, original in zip(label_centers, ordered, strict=True)) / len(ordered)
            direction = -1 if j == len(categories) - 1 else 1
            for center, (target_y, value, color) in zip(label_centers, ordered, strict=True):
                placed = center - displacement
                out += [path(xs[j]+direction*5,target_y,xs[j]+direction*13,placed,color),
                        label(f"{value:,.0f}",xs[j]+direction*15,placed+4,
                              anchor="end" if direction < 0 else "start",size=12,color=color,bold=True)]
    return canvas(out, w, h)


def columns(categories, series, *, limit=None):
    left, top, right, bottom = 56, 22, 688, 213
    ymax = limit or ceil(max(max(values) for values in series) * 1.16 / 50) * 50
    y = lambda value: bottom-value*(bottom-top)/ymax
    dx = (right-left)/len(categories)
    width = min(47, (dx-16)/len(series)-4)
    out = []
    for tick in range(5):
        value = ymax*tick/4
        out += [path(left,y(value),right,y(value)),label(f"{value:,.0f}",left-8,y(value)+4,anchor="end",size=11,color=MUTED)]
    for i, item in enumerate(categories):
        xc = left+dx*(i+.5)
        out.append(label(item,xc,bottom+24,size=13))
        for j, values in enumerate(series):
            v = values[i]
            x = xc + (j-len(series)/2)*(width+5) + 2.5
            out += [rect(x,y(v),width,bottom-y(v),PALETTE[j],2),label(f"{v:,.0f}",x+width/2,y(v)-6,size=11,bold=True)]
    return canvas(out, height=246)


def waterfall(start, changes, end, labels):
    limit = ceil(max(start, end, start+sum(v for v in changes if v > 0))*1.08/500)*500
    out, left, right, bottom, top = [], 60, 687, 221, 23
    y = lambda value: bottom - value/limit*(bottom-top)
    step, width = (right-left)/len(labels), 47
    balances = [start]
    for v in changes:
        balances.append(balances[-1]+v)
    total = [(0,start), *[(a,b) for a,b in zip(balances, balances[1:])], (0,end)]
    for tick in range(5):
        val=limit*tick/4
        out += [path(left,y(val),right,y(val)),label(f"{val:,.0f}",left-7,y(val)+4,anchor="end",size=11,color=MUTED)]
    for i, ((a,b), name) in enumerate(zip(total, labels, strict=True)):
        cx = left+step*(i+.5)
        out.append(rect(cx-width/2,y(max(a,b)),width,max(2,abs(y(a)-y(b))),PALETTE[0] if i in (0,len(labels)-1) else (PALETTE[1] if b>=a else "#ac5f50"),2))
        out.append(label(f"{b:,.0f}" if i in (0,len(labels)-1) else f"{b-a:+,.0f}",cx,y(max(a,b))-6,size=11,bold=True))
        out.append(label(name,cx,bottom+20,size=10))
        if i+1 < len(labels):
            out.append(path(cx+width/2,y(b),cx+step-width/2,y(b),MUTED,1,True))
    return canvas(out,height=255)


def mix(labels, rows, *, names=None):
    out, left, width = [], 115, 586
    for i, (name, values) in enumerate(zip(labels, rows, strict=True)):
        y = 28 + i*55
        out.append(label(name,left-9,y+19,anchor="end",size=13,bold=True))
        x = left
        for j, value in enumerate(values):
            size = value * width / 100
            out.append(rect(x,y,size,34,PALETTE[j],0))
            if size > 42:
                out.append(label(f"{value:.1f}%",x+size/2,y+22,size=12,color="white" if j in (0,1) else INK,bold=True))
            x += size
    return canvas(out,height=32+55*len(labels))


def ranks(labels, values):
    out, width = [], 507
    for i, (name, value) in enumerate(zip(labels, values, strict=True)):
        y = 15+i*37
        out += [label(name,98,y+17,anchor="end"),rect(111,y,width,23,"#edf2f4",3),
                rect(111,y,value*width/50,23,PALETTE[0] if i==0 else PALETTE[1],3),
                label(f"{value:.2f}%",min(111+value*width/50+12,640),y+17,anchor="start",bold=True,size=12)]
    return canvas(out,height=24+37*len(labels))


def slope(labels, start, end, *, limit=None):
    ymax=limit or ceil(max(*start,*end)*1.14/100)*100
    x1,x2,top,bottom=260,475,28,184
    y=lambda v: bottom-v*(bottom-top)/ymax
    out = [path(x1,top,x1,bottom),path(x2,top,x2,bottom),label("2025年末",x1,212),label("2026年9月末",x2,212)]
    previous_y = [0, 0]
    for label_idx, i in enumerate(sorted(range(len(labels)),key=lambda j: start[j],reverse=True)):
        name,a,b=labels[i],start[i],end[i]
        color=PALETTE[label_idx % len(PALETTE)] if b>=a else "#ac5f50"
        high_a=max(y(a),previous_y[0]+16); high_b=max(y(b),previous_y[1]+16)
        previous_y=[high_a,high_b]
        out += [path(x1,y(a),x2,y(b),color,2.7),label(f"{name} {a:,.0f}",x1-9,high_a+4,anchor="end",size=12),
                label(f"{b:,.0f}",x2+8,high_b+4,anchor="start",size=12,bold=True)]
    return canvas(out,height=244)


def heatmap(row_labels, column_labels, matrix):
    out=[]
    min_value=min(map(min,matrix)); max_value=max(map(max,matrix))
    colors=("#eef4f3","#d7e9e5","#bad9d2","#93c1b8","#679d93")
    width=(700-160)/len(column_labels)
    for j,name in enumerate(column_labels):
        out.append(label(name,150+(j+.5)*width,25,bold=True))
    for i,(name,values) in enumerate(zip(row_labels,matrix,strict=True)):
        y=37+i*44
        out.append(label(name,136,y+26,anchor="end",size=14))
        for j,value in enumerate(values):
            idx=min(4,int(5*(value-min_value)/(max_value-min_value or 1)))
            x=150+j*width
            out += [rect(x+2,y+1,width-4,39,colors[idx],3),label(f"{value:,.0f}",x+width/2,y+26,bold=True,size=15)]
    return canvas(out,height=46+44*len(row_labels))
