import { Link } from '../components/Link'
import { usePageTitle } from '../lib/hooks'

export function Missing({ path }: { path: string }) {
  usePageTitle('Page not found')
  return (
    <>
      <div className="page-head">
        <h1>There’s no page here</h1>
      </div>
      <p>
        Nothing lives at <code>{path}</code>. Try <Link to="/">your work</Link> or the{' '}
        <Link to="/status">cluster status</Link>.
      </p>
    </>
  )
}
