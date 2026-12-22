# Papers behind Lamina

Some of Lamina's features start from an idea in a research paper. This page names each paper, gives its DOI, and says
what Lamina took from it. Lamina takes ideas, not code: each feature here is its own implementation, and any mistake in
it is ours.

| Paper | What Lamina took from it | Since |
|---|---|---|
| P. Gray, S. K. Scott. *Autocatalytic reactions in the isothermal, continuous stirred tank reactor.* Chemical Engineering Science 39(6), 1984. [10.1016/0009-2509(84)87017-7](https://doi.org/10.1016/0009-2509%2884%2987017-7) | The pattern pop-up: the reaction of two substances that it steps on a tile, with a feed rate and a kill rate. | 0.5.0 |
| J. E. Pearson. *Complex patterns in a simple system.* Science 261(5118), 1993. [10.1126/science.261.5118.189](https://doi.org/10.1126/science.261.5118.189) | The pattern pop-up: when the two substances also spread, feed and kill decide if spots, stripes or mazes grow. The values of the ten starting patterns are our own. | 0.5.0 |
| J. Mitani, H. Suzuki. *Making papercraft toys from meshes using strip-based approximate unfolding.* ACM Transactions on Graphics 23(3), 2004. [10.1145/1015706.1015711](https://doi.org/10.1145/1015706.1015711) | Folded Panels: a layout in long strips, which bend smoothly. Ours is a simpler route: the mesh is not rebuilt as strips. Since 0.5.0, *soft folds*: paper and card bend over a small fold without a score line. The 5° limit is ours. | 0.1.0, 0.5.0 |
| W. Liu, K. Tai. *Optimal design of flat patterns for 3D folded structures by unfolding with topological validation.* Computer-Aided Design 39(10), 2007. [10.1016/j.cad.2007.05.015](https://doi.org/10.1016/j.cad.2007.05.015) | Folded Panels: between two layouts with the same number of panels, the more compact one wins. | 0.1.0 |
| S. Takahashi, H.-Y. Wu, S. H. Saw, C.-C. Lin, H.-C. Yen. *Optimized topological surgery for unfolding 3D meshes.* Computer Graphics Forum 30(7), 2011. [10.1111/j.1467-8659.2011.02053.x](https://doi.org/10.1111/j.1467-8659.2011.02053.x) | Folded Panels: try several layouts and keep the one with the fewest panels. Since 0.5.0 the seam numbers are an order for the gluing, as their printed hints are. Theirs starts with the sharp edges. Ours goes on from a corner that is already joined. | 0.1.0, 0.5.0 |
| R. Straub, H. Prautzsch. *Creating optimized cut-out sheets for paper models from meshes.* Karlsruhe Reports in Informatics 2011,36. [KIT library](https://publikationen.bibliothek.kit.edu/1000025577) (it has no DOI; we read the slides of the 2005 talk) | Folded Panels: grow a tree of faces, start a new panel where faces would overlap, and put a tab on one side of each seam. | 0.1.0 |
| T. Haenselmann, W. Effelsberg. *Optimal strategies for creating paper models from 3D objects.* Multimedia Systems 18, 2012. [10.1007/s00530-012-0273-1](https://doi.org/10.1007/s00530-012-0273-1) | Folded Panels: the order in which faces join a panel changes the number of panels, so Lamina tries more than one order. | 0.1.0 |
| R. Dewil, P. Vansteenwegen, D. Cattrysse. *Construction heuristics for generating tool paths for laser cutters.* International Journal of Production Research 52(20), 2014. [10.1080/00207543.2014.895064](https://doi.org/10.1080/00207543.2014.895064) | Cut files: the holes of a part first, then its outline, then the nearest part. About half the travel with the beam off. | 0.4.3 |
| Z. Xi, Y. Kim, Y. J. Kim, J.-M. Lien. *Learning to segment and unfold polyhedral mesh from failures.* Computers & Graphics 58, 2016. [10.1016/j.cag.2016.05.022](https://doi.org/10.1016/j.cag.2016.05.022) | Folded Panels, *thorough*: unfold the model again with a random direction that ranks the edges, and keep the best. Ours lays strips along that direction, five times. The learning from failed layouts is not in Lamina. | 0.5.0 |
| M. Bhargava, C. Schreck, M. Freire, P.-A. Hugron, S. Lefebvre, S. Sellán, B. Bickel. *Mesh simplification for unfolding.* Computer Graphics Forum 44(1), 2025. [10.1111/cgf.15269](https://doi.org/10.1111/cgf.15269) | Modify form: measure how far the changed shape is from the original, and say it under the model. | 0.4.3 |

[How the unfolding works](folded-panels.md) compares more unfolding papers with what Lamina does.

Do you know a paper that Lamina should learn from, or do you see a mistake in a credit? Open an
[issue](https://github.com/marcelfarres/lamina/issues).
