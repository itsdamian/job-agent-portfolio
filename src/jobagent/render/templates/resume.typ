// One-page resume. All content arrives as data.json next to this file; nothing is hard-coded here.
// Every value is inserted as a string, never parsed as markup, so a bullet cannot change the layout.
#let d = json("data.json")
#let size = d.body_size * 1pt

#set page(paper: "a4", margin: (x: 16mm, top: 13mm, bottom: 13mm))
#set text(font: "Noto Sans TC", size: size, lang: d.lang, fill: rgb("#1a1a1a"))
#set par(leading: 0.5em, spacing: 0.55em)
#set list(marker: [•], body-indent: 0.55em, indent: 0.2em, spacing: 0.4em)

#let accent = rgb("#1f3a5f")

#let section(title) = {
  v(0.7em)
  block(below: 0.35em, text(weight: "bold", size: size * 1.05, fill: accent)[#title])
  line(length: 100%, stroke: 0.6pt + accent)
  v(0.2em)
}

#let entry(e) = {
  grid(
    columns: (1fr, auto),
    column-gutter: 1em,
    {
      text(weight: "bold")[#e.title]
      if e.organisation != none { [, #e.organisation] }
    },
    if e.period != none { text(fill: rgb("#444444"))[#e.period] },
  )
  if e.bullets.len() > 0 {
    list(..e.bullets.map(b => [#b.text]))
  }
  v(0.2em)
}

#align(center)[
  #text(weight: "bold", size: size * 2)[#d.name]
  #if d.contact.len() > 0 {
    linebreak()
    d.contact.join("  |  ")
  }
  #if d.headline != none {
    linebreak()
    text(fill: accent, weight: "bold")[#d.headline]
  }
]

#if d.skills.len() > 0 {
  section(d.labels.skills)
  d.skills.join(", ")
}

#section(d.labels.experience)
#for e in d.experience { entry(e) }

#if d.education.len() > 0 {
  section(d.labels.education)
  for e in d.education { entry(e) }
}

// The program asks where the content ends (page count and height used) with `typst query`.
#context {
  let pos = here().position()
  [#metadata((
    pages: counter(page).final().first(),
    page: here().page(),
    y_pt: pos.y.pt(),
    page_height_pt: page.height.pt(),
    bottom_margin_pt: 13mm.pt(),
    top_margin_pt: 13mm.pt(),
  )) <resume-end>]
}
