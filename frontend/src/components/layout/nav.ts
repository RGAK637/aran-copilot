import { CheckSquare, FileWarning, Network, ShieldAlert, Store } from 'lucide-react'
import type { RoleCapabilities } from '../../hooks/useAuthSession'

export type NavTabId = 'cases' | 'disputes' | 'approvals' | 'security' | 'merchant'

export interface NavItem {
  id: NavTabId
  label: string
  description: string
  icon: typeof Network
}

export function getVisibleNavItems(capabilities: RoleCapabilities): NavItem[] {
  if (capabilities.isMerchantUser) {
    return [
      {
        id: 'merchant',
        label: 'Merchant Portal',
        description: 'Scoped profile & disputes',
        icon: Store,
      },
    ]
  }

  const items: NavItem[] = []
  if (capabilities.isInternalOps) {
    items.push(
      {
        id: 'cases',
        label: 'Cases & Ring Graph',
        description: 'Triage, entities & unmask',
        icon: Network,
      },
      {
        id: 'disputes',
        label: 'Disputes & Search',
        description: 'SLA queue, RRF & POL-07',
        icon: FileWarning,
      },
      {
        id: 'approvals',
        label: 'Approvals Queue',
        description: 'Dual control & lifecycle',
        icon: CheckSquare,
      },
    )
  }

  if (capabilities.canViewSecurityUsage) {
    items.push({
      id: 'security',
      label: 'Security & Usage',
      description: 'Audit logs & AI gateway',
      icon: ShieldAlert,
    })
  }

  return items
}
