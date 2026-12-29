# 9. Ledgers

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Interfaces between layers](interfaces.md) · Next: [Tuning a world and imaginary worlds](making-and-tuning.md)

![Craton map. Red cratons are older than the run, orange ones formed during it, grey is ordinary land crust, teal is welded or torn belt crust, and dark blue is ocean crust.](../img/user-guide/craton.png)

*This map colours the old strong cores of continents. Every gain and loss of craton rock is written into an account, and the account is checked against what the map still shows.*

## What a ledger is

A **ledger** is simply an account book. Whenever a process moves rock, water, ice, or sediment from one store to another, both sides write the amount down. At the end of the step the book must balance. What went in, minus what went out, must equal the change in what is stored.

If the book balances to the last drop, the process kept everything it moved. If a leftover amount appears, called a **residual**, something gained or lost material without writing it down. A growing residual is a fault with a number attached, which makes it far easier to hunt than a vague feeling that a lake looks wrong.

Most ledgers are read as numbers in the stats display, not drawn on maps. The craton map above is the exception, because it colours the very thing its account tracks.

## The main accounts

The **rock account** for the mountain-range world tracks four numbers: crust added by the collision, sediment carried out by water and ice, rock exchanged at the map edges, and crust bent by flexing. In one long wet run, about 560,000 cubic kilometres of crust were added, about 463,000 were carried out as sediment, and the rest is explained by edge exchange and bending. Leave any one number out and roughly a fifth of the range would appear or vanish with no cause.

The **lake account** tracks water stored, water dried into the air, water spilling out, and water passed between lakes. The **river account** tracks rain and melt coming in, water held in channels, and water delivered to lakes and the sea. The land water account also names groundwater: rain runoff moved underground past closed basins is written down as moved between places (it cancels), and the part that comes back at the sea is written as ocean discharge.

The **ice account** tracks snowfall kept, meltwater released, and ice lost at the margins. Each ice body has its own book, and it must balance on its own.

The **craton account** records each way old core rock is destroyed: torn by rifting, dragged down where plates dive, broken off from below, reworked in collisions, worn away, or removed when tiles are deleted. One catch-all entry is kept apart from the real causes. If that entry grows, the account is confessing that it does not know where the rock went.

The **plateau account** follows the thick rock that mantle plumes erupt onto the seafloor. It records what was erupted, what is still there, and each way it left: thinned, dragged down, turned into land crust, or dropped because the column it rode on became too thin to hold it, for example after a sideways fault moved it.

The **air account** tracks water vapour taken up from the sea, rain dropped, and vapour given back by forests. Over a full step, global rain and global evaporation must nearly match, because the air cannot store much water for long.

## How to read a leftover amount

A leftover of almost exactly zero means the book balances. A small steady leftover usually names a real planned loss, such as water lost while travelling down a dry river bed, and that loss belongs in the account by name. A leftover that jumps in one step names the step to study. A leftover that grows every step names a slow leak, and the seam between layers in [Interfaces between layers](interfaces.md) is the first place to look.

The point of all this bookkeeping is trust. When the books balance, you can believe the story the maps tell. When they do not, the books tell you which store to open first.

## Try it

Run the range world warm and wet for a long span and read its four rock numbers together. Then ask where each cubic kilometre went. If you can answer for all four, you understand the range.
