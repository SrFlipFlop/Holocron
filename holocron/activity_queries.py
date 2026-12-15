"""SQL filtering and usage rollups over durable attempts."""


def filters(cutoff, task_type):
    clauses, values = [], []
    if cutoff:
        clauses.append('a.started_at >= ?')
        values.append(cutoff)
    if task_type:
        clauses.append('a.task_type = ?')
        values.append(task_type)
    return ' AND '.join(clauses) or '1', values


def aggregates(connection, cutoff, task_type, now_iso, group):
    """Aggregate quantities without hydrating each attempt or conflating unknown usage."""
    where, values = filters(cutoff, task_type)
    groups = {
        'task': ('task_type',), 'source': ('item_id',),
        'provider': ("COALESCE(provider,'local')", "COALESCE(model,'none')", 'billing_mode'),
        'day': ("substr(COALESCE(started_at,'unknown'),1,10)",),
    }[group]
    expressions = ['COUNT(*) AS attempts']
    for key, origin in [('measured_attempts','provider_reported'), ('estimated_attempts','local_estimate'),
                        ('unavailable_attempts','unavailable'), ('no_inference_attempts','not_applicable')]:
        condition = "origin NOT IN ('provider_reported','local_estimate','not_applicable')" if key == 'unavailable_attempts' else "origin='" + origin + "'"
        expressions.append(f'SUM({condition}) AS {key}')
    for key, column, origin in [('in','input_quantity','provider_reported'), ('out','output_quantity','provider_reported'),
                                ('tot','total_quantity','provider_reported'), ('est_in','estimate_input_quantity','local_estimate'),
                                ('est_out','estimate_output_quantity','local_estimate')]:
        qty = key if key.startswith('est') else key + '_qty'
        expressions.append(f"SUM(CASE WHEN origin='{origin}' THEN {column} END) AS {qty}")
        expressions.append(f"SUM(origin='{origin}' AND {column} IS NOT NULL) AS {key}_known")
    expressions.extend([
        "SUM(origin='provider_reported' AND (input_quantity IS NULL OR output_quantity IS NULL OR total_quantity IS NULL)) AS partial_measured",
        "group_concat(DISTINCT CASE WHEN origin='provider_reported' THEN usage_unit END) AS units",
        "group_concat(DISTINCT CASE WHEN origin='local_estimate' THEN estimate_unit END) AS est_units",
        "group_concat(DISTINCT billing_mode) AS billing_modes",
        "SUM(cost_origin IN ('provider_reported','verified_pricing') AND cost_usd IS NOT NULL) AS known_cost_attempts",
        "COALESCE(SUM(CASE WHEN cost_origin IN ('provider_reported','verified_pricing') THEN cost_usd END),0) AS cost_usd",
    ])
    sql = (
        'WITH normalized AS (SELECT a.*,CASE '
        "WHEN usage_origin='provider_reported' THEN 'provider_reported' "
        "WHEN usage_origin='not_applicable' OR stage='prepare' THEN 'not_applicable' "
        "WHEN a.status='running' AND a.job_id IS NOT NULL AND "
        "(j.id IS NULL OR j.status<>'running' OR (j.lease_until IS NOT NULL AND julianday(j.lease_until)<=julianday(?)) "
        "OR (a.claim_token IS NOT NULL AND a.claim_token<>'' AND j.claim_token IS NOT NULL AND j.claim_token<>'' AND a.claim_token<>j.claim_token)) THEN 'unavailable' "
        'ELSE usage_origin END AS origin FROM processing_attempts a LEFT JOIN jobs j ON j.id=a.job_id WHERE ' + where + ') '
        'SELECT ' + ','.join(groups + tuple(expressions)) + ' FROM normalized GROUP BY ' + ','.join(groups)
    )
    cursor = connection.execute(sql, [now_iso] + values)
    names = [entry[0] for entry in cursor.description][len(groups):]
    result = {}
    for row in cursor:
        key = row[0] if len(groups) == 1 else tuple(row[:len(groups)])
        bucket = dict(zip(names, row[len(groups):]))
        for field in ('units', 'est_units', 'billing_modes'):
            bucket[field] = set((bucket[field] or '').split(',')) - {''}
        result[key] = bucket
    return result
