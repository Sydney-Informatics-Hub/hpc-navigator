import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { Markdown } from './Markdown'

describe('Markdown for site pack pages', () => {
  it('reads headings, lists, emphasis, code and links', () => {
    const { container } = render(
      <Markdown
        shift={2}
        text={[
          '# Access',
          '',
          '## Getting access',
          '',
          '- **Per project**, not per person. *(docs: guide §7.1)*',
          '- Sign in at <https://gpu.example.org/> with `runai login`,',
          '  in your own terminal.',
          '1. Go to [DashR](https://dashr.example.org/).',
          '2. Turn it on.',
          '',
          'A paragraph',
          'over two lines.',
        ].join('\n')}
      />,
    )
    expect(screen.getByRole('heading', { level: 3, name: 'Access' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 4, name: 'Getting access' })).toBeInTheDocument()
    const [ul, ol] = screen.getAllByRole('list')
    expect(ul.tagName).toBe('UL')
    expect(ol.tagName).toBe('OL')
    expect(ul.children[0].querySelector('strong')).toHaveTextContent('Per project')
    expect(ul.children[1]).toHaveTextContent('Sign in at https://gpu.example.org/ with runai login, in your own terminal.')
    expect(screen.getByRole('link', { name: 'DashR' })).toHaveAttribute('href', 'https://dashr.example.org/')
    expect(screen.getByRole('link', { name: 'https://gpu.example.org/' })).toHaveAttribute('rel', 'noreferrer noopener')
    expect(container.querySelector('code')).toHaveTextContent('runai login')
    expect(screen.getByText('A paragraph over two lines.')).toBeInTheDocument()
  })

  it('never turns text into HTML, nor other links than http(s)', () => {
    const { container } = render(
      <Markdown text={'<img src=x onerror=alert(1)> [click](javascript:alert(1)) <b>bold</b>'} />,
    )
    expect(container.querySelector('img, b, script')).toBeNull()
    expect(screen.queryByRole('link')).toBeNull()
    expect(container).toHaveTextContent('<img src=x onerror=alert(1)>')
    expect(container).toHaveTextContent('<b>bold</b>')
    expect(container).not.toHaveTextContent('javascript')
  })
})
