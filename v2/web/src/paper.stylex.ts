import * as stylex from '@stylexjs/stylex'

export const paper = stylex.defineVars({
  page:'#f0f0f0', sheet:'#f9f9f8', ink:'#0f0f0f', sub:'#535250', rule:'#bfbfbf',
  signal:'#8f2424', blue:'#234353', green:'#155042', ochre:'#753f18',
})

export const night = stylex.createTheme(paper,{
  page:'#0e0d0c', sheet:'#141311', ink:'#ece8e1', sub:'#b9b4a9', rule:'#4a4740',
  signal:'#ff5b1f', blue:'#a9c9d9', green:'#99d5c6', ochre:'#edb584',
})

const styles = stylex.create({
  palette:{
    '--paper':paper.page, '--sheet':paper.sheet, '--ink':paper.ink, '--sub':paper.sub, '--rule':paper.rule,
    '--signal':paper.signal, '--blue':paper.blue, '--green':paper.green, '--ochre':paper.ochre,
  },
})

export const paletteClass = stylex.props(styles.palette).className!
export const nightClass = stylex.props(night).className!
