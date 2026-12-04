// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// Display-only identity; never selects or changes a site or saved plan.
export function describeIdentity(config,status,selection,isPlanner) {
  const sites=config?.sites??[];
  const configured=sites.find(site=>site.id===config.active_site_id)??null;
  const fullSite=site=>site?`${site.name} · ${site.timezone}`:'None selected';
  const selected=isPlanner&&selection?selection:{site:configured,source:'Configured default'};
  return {
    name:config?.completed?config.observatory_name:'Asterielle',
    site:`${selected.source}: ${fullSite(selected.site)}`,
    defaultSite:`Configured default: ${fullSite(configured)}`,
    siteCount:sites.length,
    pending:!config?.completed,
    recovery:status==='recovery_required',
  };
}
