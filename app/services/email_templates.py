from html import escape


def action_email(
    *, title: str, intro: str, label: str, url: str,
    facts: tuple[tuple[str, str], ...] = (),
    note: str = "", preparation: str = "",
) -> dict[str, str]:
    """Render the same message as plain text and email-safe HTML."""
    accent = "#2346CE"
    safe_url = escape(url, quote=True)
    text_parts = [title, intro]
    if facts:
        text_parts.append("\n".join(f"{name}: {value}" for name, value in facts))
    if preparation:
        text_parts.append(f"Preparation\n{preparation}")
    text_parts.append(f"{label}\n{url}")
    if note:
        text_parts.append(note)

    details = "".join(
        f'<tr><th scope="row" class="rule muted" align="left" valign="top" width="88" '
        f'style="width:88px;padding:10px 12px 10px 0;border-top:1px solid #E7E7E7;'
        f'color:#52525B;font-weight:600;font-size:14px;line-height:21px">{escape(name)}</th>'
        f'<td class="rule" valign="top" style="padding:10px 0;border-top:1px solid #E7E7E7;'
        f'font-size:14px;line-height:21px;overflow-wrap:anywhere">{escape(value)}</td></tr>'
        for name, value in facts
    )
    if details:
        details = f'<table width="100%" cellspacing="0" cellpadding="0" border="0" style="margin:0 0 24px">{details}</table>'
    prep = ""
    if preparation:
        safe_preparation = "<br>".join(escape(line) for line in preparation.splitlines())
        prep = (
            '<h2 style="margin:0 0 4px;font-size:16px;line-height:24px">Preparation</h2>'
            f'<p class="muted" style="margin:0 0 24px;color:#52525B;line-height:24px">{safe_preparation}</p>'
        )
    note_html = (
        f'<p class="muted" style="margin:20px 0 0;color:#52525B;font-size:14px;line-height:21px">{escape(note)}</p>'
        if note else ""
    )
    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <meta name="supported-color-schemes" content="light dark">
  <title>{escape(title)}</title>
  <style>
    :root {{ color-scheme: light dark; supported-color-schemes: light dark; }}
    @media (prefers-color-scheme: dark) {{
      .canvas {{ background-color:#141414 !important; }}
      .sheet {{ background-color:#1D1D1D !important; color:#F5F5F5 !important; }}
      .muted {{ color:#C6C6CD !important; }}
      .rule {{ border-color:#36363A !important; }}
      .fallback {{ color:#A8B9FF !important; }}
    }}
  </style>
</head>
<body class="canvas" style="margin:0;background-color:#F5F5F5">
  <div style="display:none;max-height:0;overflow:hidden;mso-hide:all">{escape(intro)}</div>
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
    <tr><td align="center" style="padding:24px 12px">
      <!--[if mso]><table role="presentation" width="568" align="center"><tr><td><![endif]-->
      <table class="sheet" role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0"
             style="max-width:568px;background-color:#FFFFFF;color:#0A0A0A;font-family:Arial,Helvetica,sans-serif">
        <tr><td style="padding:20px 24px;border-top:4px solid {accent};font-size:22px;line-height:28px;font-weight:700">AiiN</td></tr>
        <tr><td class="rule" style="padding:24px;border-top:1px solid #E7E7E7;overflow-wrap:anywhere">
          <h1 style="margin:0 0 12px;font-size:30px;line-height:34px;letter-spacing:-.7px">{escape(title)}</h1>
          <p class="muted" style="margin:0 0 24px;color:#52525B;font-size:16px;line-height:24px">{escape(intro)}</p>
          {details}
          {prep}
          <table role="presentation" cellspacing="0" cellpadding="0" border="0">
            <tr><td bgcolor="{accent}" style="background-color:{accent};border-radius:4px;mso-padding-alt:12px 18px">
              <a href="{safe_url}" style="display:inline-block;padding:12px 18px;mso-padding-alt:0;color:#FFFFFF;
                 font-size:16px;line-height:22px;font-weight:700;text-decoration:none">{escape(label)}</a>
            </td></tr>
          </table>
          {note_html}
        </td></tr>
        <tr><td class="rule muted" style="padding:16px 24px 24px;border-top:1px solid #E7E7E7;
                color:#52525B;font-size:13px;line-height:20px">
          <p style="margin:0 0 4px">If the button doesn't work, copy and paste this link into your browser.</p>
          <a class="fallback" href="{safe_url}" style="color:{accent};text-decoration:underline;
             word-break:break-all;overflow-wrap:anywhere">{safe_url}</a>
        </td></tr>
      </table>
      <!--[if mso]></td></tr></table><![endif]-->
    </td></tr>
  </table>
</body>
</html>"""
    return {"text": "\n\n".join(text_parts) + "\n", "html": html}
