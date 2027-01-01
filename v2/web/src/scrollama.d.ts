declare module 'scrollama' {
  type Step = { index: number; element: Element; direction: string }
  type Instance = {
    setup: (opts: { step: string; offset?: number; progress?: boolean }) => Instance
    onStepEnter: (cb: (row: Step) => void) => Instance
    resize: () => void
    destroy: () => void
  }
  export default function scrollama(): Instance
}
