import { Notice } from './ui'

const labels = {
  sessions: '团次', investigators: '调查员', portrait_versions: '画像版本',
  life_profiles: '人生档案', screenings: '回放校对', limits: '放映室限阅',
  reviews: '卷宗校对', grants: '解密与素材授权',
}
type Key = keyof typeof labels
export type RestoreDifference = Record<Key, { added: number; removed: number; changed: number }> & {
  guard: string
  privacy: { wider_limits: number; wider_reviews: number }
}

export function RestoreSummary({ name, diff }: { name: string; diff: RestoreDifference }) {
  const { wider_limits: limits, wider_reviews: reviews } = diff.privacy
  const grants = diff.grants.added + diff.grants.changed
  const warnings = [
    limits > 0 && `${limits} 句限阅将移除或放宽`,
    reviews > 0 && `${reviews} 条卷宗校对可能扩大可见范围`,
    grants > 0 && `${grants} 项解密或素材授权将新增或变更`,
  ].filter(Boolean)
  return <div className="restore-summary">
    <p>将用「{name}」替换整个档案库。恢复前会自动保存当前档案。</p>
    {warnings.length > 0 && <Notice tone="info">
      <strong>分享范围可能扩大</strong>
      <div>{warnings.join('，')}。恢复后请重新预览各玩家和公共视角，再分享文件。</div>
    </Notice>}
    <table aria-label="备份差异">
      <thead><tr><th>内容</th><th>新增</th><th>移除</th><th>修改</th></tr></thead>
      <tbody>{(Object.keys(labels) as Key[]).map(key => {
        const { added, removed, changed } = diff[key]
        if (!added && !removed && !changed && !['sessions', 'investigators', 'portrait_versions'].includes(key)) return null
        return <tr key={key}><th scope="row">{labels[key]}</th>
          {[added, removed, changed].map((n, i) => <td key={i}>{n ? <strong>{n}</strong> : '0'}</td>)}
        </tr>
      })}</tbody>
    </table>
    <p className="muted">限阅按句统计，和回放校对可能重叠。恢复后，传记自动续写需重新授权。</p>
  </div>
}
