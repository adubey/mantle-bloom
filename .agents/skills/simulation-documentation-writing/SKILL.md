---
name: simulation-documentation-writing
description: Write Mantle-Bloom simulation-model guide pages (docs/simulation-model/) for an advanced high-school reader, leading with real renders and plain-language explanation of how the simulation works.
---

# Simulation documentation writing

Use this skill when writing or revising the simulation-model guide
(`docs/simulation-model.md` and `docs/simulation-model/*.md`). For general project
documentation, use the `documentation` skill as well.

## Reader and voice

- Write for an advanced high-school student: use real terms (tectonic plate, discharge,
  convergence, isostasy) and define each one plainly where it first appears.
- Build short chains of cause and effect: name the input, the change, and the visible result.
- Explain what the simulation does and why it behaves that way, in everyday words first.
- Describe the simulation itself: systems, mechanisms, magnitudes, and limits.

## Pictures first

- Open each section with a real render or screenshot of actual model output, and caption it
  with what it shows, which world it came from, and any setting that matters (projection,
  temperature, elapsed time). Name Earth as Earth when the picture is Earth.
- Put explanatory text between pictures: one picture, discussion, then the next picture.
- Choose the picture that shows the mechanism the section explains (points for tiles, side
  view for lithosphere, biome map for biomes), zoomed so the relevant feature is visible.
- Regenerate guide images with `bin/debug/capture_user_guide_images.py` and record the
  source of each image in `docs/img/user-guide/README.md`, so quoted numbers reproduce.
- Where a needed screenshot cannot be captured yet, insert an `[add image here: ...]`
  marker that fully describes the shot (view, world state, and what must be visible).

## Content and depth

- Keep the real mechanisms, magnitudes, and limits when reorganising: move and rephrase
  material rather than dropping it, and state limitations under Limitations.
- Name concrete things: real tools and models (GPlates, ASPECT, CESM), the source of a
  relation or equation, and published papers. Give each comparison its tradeoff, such as
  accuracy against computing cost or coupling.
- Cite papers with a link to the paper's canonical page (publisher or DOI), and collect
  every cited paper and project in the Bibliography at the end of the guide.
- State user-interface paths exactly as the user performs them, including access gates
  (for example, inspectors need an admin session and `?deb`, then Map View → Debug).
- Point to interfaces as a table of actual hand-offs: what crosses, and the form it takes.
  Give code locations as addresses that help a reader find an interface.

## Structure

- Order the guide as the planet is built: plates, glaciers, lakes and rivers, wind and
  rain, oceans, biomes, lithosphere, interfaces, ledgers, tuning and imaginary worlds,
  maps and inspectors, limitations (with data sources and bibliography at the end).
- Use headings that describe their content, and open sections with the picture and its
  explanation rather than a generic heading.
- Keep each section focused on its system, and link sideways to the section that owns a
  neighbouring mechanism.

## Before saying done

- Run the capture script and confirm quoted numbers (ice areas, discharges, thicknesses)
  match its output.
- Check every link in `docs/` resolves to a file and heading that exist, and search the
  whole repo for references to any renamed or deleted page.
- Run the frontend tests when `phaseInfo.ts` or other code links change
  (`cd frontend && npm test`), plus ruff and `quality_check.sh` when code changed.
