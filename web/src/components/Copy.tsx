import { useState } from 'react'

/** Copy a text to the clipboard, saying so where a screen reader hears it. */
export function CopyButton({ text, label }: { text: string; label: string }) {
  const [said, setSaid] = useState('')
  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      setSaid('Copied')
    } catch {
      setSaid('Your browser didn’t allow copying: select the text and copy it yourself')
    }
  }
  return (
    <span className="copy">
      <button type="button" className="button" onClick={() => void copy()}>
        {label}
      </button>
      <span role="status" className="copy-said">
        {said}
      </span>
    </span>
  )
}
