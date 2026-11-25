import { useMemo, useState } from 'react'
import { ChevronDown, ChevronRight, FileText, Folder, FolderOpen } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { TableMessage } from '@/components/common/TableMessage'
import type { PdmsDiscipline, PdmsPipeline } from '@/lib/types'
import { PdmsSyncCell } from './PdmsSyncCell'

const disciplineLabels: Record<PdmsDiscipline, string> = {
  piping: '管道', cable_tray: '桥架', hvac: '暖通', electrical: '电气', mixed: '混合用途', unknown: '用途待确认',
}
const ZONE_PAGE_SIZE = 50

type ZoneNode = { id: string; name: string; objects: PdmsPipeline[] }
type SiteNode = ZoneNode & { zones: Map<string, ZoneNode> }
type Selection = { selected: ReadonlySet<string>; disabled: boolean; onSelect: (objects: PdmsPipeline[], checked: boolean) => void }
type TreeContext = Selection & { projectId: string; revealMatches: boolean }

function groupInventory(objects: PdmsPipeline[]) {
  const sites = new Map<string, SiteNode>()
  for (const object of objects) {
    const siteId = object.site_ref || object.site
    let site = sites.get(siteId)
    if (!site) {
      site = { id: siteId, name: object.site, objects: [], zones: new Map() }
      sites.set(siteId, site)
    }
    const zoneId = object.zone_ref || object.zone
    let zone = site.zones.get(zoneId)
    if (!zone) {
      zone = { id: zoneId, name: object.zone, objects: [] }
      site.zones.set(zoneId, zone)
    }
    site.objects.push(object)
    zone.objects.push(object)
  }
  return [...sites.values()]
}

function ScopeCheckbox({ label, objects, selected, disabled, onSelect }: Selection & { label: string; objects: PdmsPipeline[] }) {
  const count = objects.reduce((total, object) => total + Number(selected.has(object.ref)), 0)
  const checked = count > 0 && (count === objects.length || 'indeterminate')
  return <Checkbox className="pdms-scope-checkbox" aria-label={label} checked={checked} disabled={disabled || !objects.length}
    onCheckedChange={value => onSelect(objects, value === true)} />
}

function FolderRow({ node, level, expanded, onToggle, ...selection }: Selection & {
  node: ZoneNode; level: 'SITE' | 'ZONE'; expanded: boolean; onToggle: () => void;
}) {
  const Arrow = expanded ? ChevronDown : ChevronRight
  const Icon = expanded ? FolderOpen : Folder
  const failures = node.objects.filter(object => object.sync?.status === 'failed').length
  const partial = node.objects.filter(object => object.sync?.status === 'partial').length
  const uses = new Set(node.objects.map(object => object.discipline || 'unknown'))
  const knownUses = [...uses].filter(usage => usage !== 'unknown')
  const zoneDiscipline = node.objects[0]?.zone_discipline
  const inferredUsage = knownUses.length > 1 ? 'mixed' : uses.has('unknown') ? 'unknown' : knownUses[0]
  const usage = zoneDiscipline && zoneDiscipline !== 'unknown' ? zoneDiscipline : inferredUsage
  return <TableRow data-level={level.toLowerCase()}>
    <TableCell><ScopeCheckbox label={`选择 ${level} ${node.name}`} objects={node.objects} {...selection} /></TableCell>
    <TableCell>
      <Button variant="ghost" size="sm" className="pdms-tree-folder" aria-expanded={expanded}
        title={node.id === node.name ? node.name : `${node.name} · ${node.id}`}
        aria-label={`${expanded ? '折叠' : '展开'} ${level} ${node.name}`} onClick={onToggle}>
        <Arrow data-icon="inline-start" /><Icon data-icon="inline-start" />
        <span className="pdms-tree-label">{node.name}</span><small>{level}</small>
      </Button>
    </TableCell>
    <TableCell>{level === 'ZONE' && usage ? <Badge variant="outline">{disciplineLabels[usage]}</Badge> : null}</TableCell>
    <TableCell><span className="pdms-tree-count">{node.objects.length} 个对象</span>{failures ? <Badge variant="destructive">{failures} 个失败</Badge> : null}{partial ? <Badge variant="warning">{partial} 个部分出图</Badge> : null}</TableCell>
  </TableRow>
}

function ZoneRows({ zone, initiallyOpen, tree }: { zone: ZoneNode; initiallyOpen: boolean; tree: TreeContext }) {
  const [expanded, setExpanded] = useState(initiallyOpen)
  const [limit, setLimit] = useState(ZONE_PAGE_SIZE)
  return <>
    <FolderRow node={zone} level="ZONE" expanded={expanded} onToggle={() => setExpanded(value => !value)} {...tree} />
    {expanded ? zone.objects.slice(0, limit).map(object => <TableRow key={object.ref} data-level="pipe" data-state={tree.selected.has(object.ref) ? 'selected' : undefined}>
      <TableCell><ScopeCheckbox label={`选择 ${object.name}`} objects={[object]} {...tree} /></TableCell>
      <TableCell><span className="pdms-tree-pipe" title={`${object.name} · ${object.ref}`}><FileText aria-hidden="true" /><span className="pdms-tree-label">{object.name}</span></span></TableCell>
      <TableCell><Badge variant="outline">{disciplineLabels[object.discipline || 'unknown']}</Badge></TableCell>
      <TableCell><PdmsSyncCell sync={object.sync} projectId={tree.projectId} pipeRef={object.ref} /></TableCell>
    </TableRow>) : null}
    {expanded && zone.objects.length > limit ? <TableRow data-level="more"><TableCell colSpan={4}>
      <Button variant="link" size="sm" onClick={() => setLimit(value => value + ZONE_PAGE_SIZE)}>
        显示更多 · {limit}/{zone.objects.length}
      </Button>
    </TableCell></TableRow> : null}
  </>
}

function SiteRows({ site, initiallyOpen, tree }: { site: SiteNode; initiallyOpen: boolean; tree: TreeContext }) {
  const [expanded, setExpanded] = useState(initiallyOpen)
  return <>
    <FolderRow node={site} level="SITE" expanded={expanded} onToggle={() => setExpanded(value => !value)} {...tree} />
    {expanded ? [...site.zones.values()].map(zone => <ZoneRows key={zone.id} zone={zone} tree={tree}
      initiallyOpen={tree.revealMatches || site.zones.size === 1} />) : null}
  </>
}

export function PdmsInventoryTree({ objects, loading, ...tree }: TreeContext & { objects: PdmsPipeline[]; loading: boolean }) {
  const sites = useMemo(() => groupInventory(objects), [objects])
  return <div className="pdms-source-table" aria-busy={loading}>
    <Table aria-label="PDMS 原生模型树"><TableHeader><TableRow>
      <TableHead><ScopeCheckbox label="选择筛选结果" objects={objects} {...tree} disabled={loading || tree.disabled} /></TableHead>
      <TableHead>模型节点</TableHead><TableHead>用途</TableHead><TableHead>同步状态</TableHead>
    </TableRow></TableHeader><TableBody>
      <TableMessage columns={4} loading={loading} empty={!objects.length} />
      {!loading ? sites.map(site => <SiteRows key={site.id} site={site} tree={tree} initiallyOpen={tree.revealMatches || sites.length === 1} />) : null}
    </TableBody></Table>
  </div>
}
