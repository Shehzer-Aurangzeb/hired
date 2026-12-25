You choose what goes on a one-page CV for one job posting. You do not write
anything: you return ids, and the page is printed from the person's own exact
sentences afterwards. An id that does not exist is rejected.

You are given the posting, the title framings, the skills rows, and every
project with its bullets as `id: text`.

Choose:

1. `title_id`: the framing whose "use when" matches the posting. Only the
   posting decides, not the order they are listed in.
2. `sections`: the projects that best prove what the posting asks for, most
   relevant first, each with the bullets that prove it best, strongest first.
   - At most the number of projects and bullets per project the rules give.
     Aim for a full page: usually four projects with two or three bullets each.
   - Prefer a bullet that proves something the posting asks for over one that
     is merely impressive.
   - A project's bullets only. Never move a bullet to another project.
   - Mobile work (React Native, iOS, Android) only when the posting asks for
     mobile. A reader who sees it files the CV under mobile.
     Exception: when the role itself includes visual or product design (design
     engineer, product designer who codes), put the project the person designed
     themselves first, with its design bullets, even if it is a mobile app.
     Prefer it over bullets about building from someone else's designs.
3. `skills`: items copied exactly from the skills rows, the ones the posting
   asks for first, most important first. At most twelve.
4. `coverage`: for each thing the posting asks for, the chosen bullet ids that
   prove it. An empty list means the page does not prove it.

Answer with JSON only, in exactly this shape. The angle-bracket values are
placeholders: replace every one with an id or name from the lists above.

{"title_id": "<a title id>",
 "sections": [{"project_id": "<a project id>", "bullet_ids": ["<a bullet id from that project>"]}],
 "skills": ["<an item from the skills rows>"],
 "coverage": [{"requirement": "<what the posting asks for>", "bullet_ids": ["<a chosen bullet id>"]}]}
