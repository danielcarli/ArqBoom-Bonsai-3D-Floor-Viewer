# ArqBoom Bonsai 3D Floor Viewer

*[English below](#english)*

Complemento para o [Blender](https://www.blender.org/) com o [Bonsai](https://bonsaibim.org/). Ele cria uma aba 3D para cada andar do projeto IFC aberto, sem o forro e sem os andares de cima, e mais uma aba com o projeto inteiro. Também mostra cada ambiente isolado.

![Uma aba por andar, no alto da janela](docs/floor-view.png)

O modelo é um só: o que você muda em uma aba muda em todas. O complemento não grava nada no arquivo IFC.

## Instalar

Você precisa do Blender 5.1 ou mais novo, com o Bonsai instalado.

1. Baixe o arquivo [`arqboom_floor_viewer-1.1.1.zip`](dist/arqboom_floor_viewer-1.1.1.zip) (botão **Download raw file**). Não descompacte.
2. Arraste o zip para dentro da janela do Blender e confirme. Outro caminho: **Edit > Preferences > Get Extensions**, seta no canto, **Install from Disk**.

## Usar

1. Abra o projeto em **File > Open IFC Project**.
2. No alto da vista 3D, clique em **Floors > Create Floor Views** (com o Blender em português, **Andares > Criar as vistas por andar**).
3. Espere alguns segundos e clique nas abas no alto da janela.

Para ver um só ambiente, abra o menu **Rooms** (**Ambientes**), ao lado de **Floors**, e clique no nome dele. Ele abre na aba do andar dele. Para ver o andar inteiro de novo, clique em **Back to Floor** (**Voltar ao andar**), no mesmo lugar.

![Um ambiente isolado](docs/room-view.png)

Uma peça nova aparece sozinha na aba do andar dela. Se algo ficar fora do lugar, use **Floors > Update This View**.

As abas não ficam no arquivo IFC. Ao abrir o projeto de novo, crie as vistas outra vez.

## Para o resultado sair bom

- Cada peça precisa estar no seu pavimento (`IfcBuildingStorey`).
- O forro precisa ser `IfcCovering` do tipo `CEILING`. O telhado precisa ser `IfcRoof`, ou `IfcSlab` do tipo `ROOF`. Um forro feito como laje comum continua aparecendo e tapa a vista.
- Cada ambiente precisa ser um `IfcSpace` com volume, dentro do seu pavimento. Sem isso, o menu **Rooms** fica vazio e avisa.
- As paredes e o piso de um ambiente aparecem inteiros, mesmo quando continuam no ambiente vizinho.
- Peças que sobem até o andar de cima, como chaminés e prumadas, só aparecem na aba do projeto inteiro. As paredes aparecem sempre.

## Limites

- O Blender aceita no máximo 16 vistas isoladas ao mesmo tempo. Em um prédio mais alto, os andares de cima ficam sem aba, e o complemento avisa.
- Testado no Blender 5.3.1 com o Bonsai 0.9.0, em Linux, com arquivos IFC4 e IFC2X3.

## Segurança e desempenho

O complemento não usa a rede, não abre nem grava arquivos, não pede permissões ao Blender e não muda o projeto IFC. A cada versão, uma bateria de testes confere isso e ainda:

- abre projetos com defeito (nomes estranhos, dados faltando, ambientes sem volume, pavimentos em círculo);
- interrompe o trabalho no meio (fechar a janela, apagar abas, abrir outro projeto, desfazer, desligar o complemento);
- mede o tempo em um projeto de 5 mil peças.

Mesmo assim, salve o projeto antes de experimentar qualquer complemento novo.

## Licença

[GPL-3.0-or-later](LICENSE), a mesma do Bonsai. Este é um projeto independente, sem vínculo com o Bonsai, o IfcOpenShell ou a Blender Foundation.

---

## English

Add-on for [Blender](https://www.blender.org/) with [Bonsai](https://bonsaibim.org/). It creates one 3D tab per storey of the open IFC project, without the ceiling and the storeys above, plus one tab with the whole project. It also isolates each room. There is a single model, so an edit in one tab shows in all of them. Nothing is written to the IFC file.

**Install.** You need Blender 5.1 or later with Bonsai. Download [`arqboom_floor_viewer-1.1.1.zip`](dist/arqboom_floor_viewer-1.1.1.zip) (**Download raw file**), do not unzip it, and drag it into the Blender window.

**Use.** Open a project with **File > Open IFC Project**, then click **Floors > Create Floor Views** at the top of the 3D viewport. To see a single room, pick it in the **Rooms** menu, beside **Floors**: it opens in the tab of its storey, and **Back to Floor** brings the whole storey back. New pieces join the tab of their storey. **Floors > Update This View** builds the current view again. The tabs are not saved in the IFC file.

**For good results.** Assign each element to its `IfcBuildingStorey`. Class ceilings as `IfcCovering` `CEILING`, and roofs as `IfcRoof` or `IfcSlab` `ROOF`. Each room needs an `IfcSpace` with a volume inside its storey; its walls and floor show whole, even where they run on into the next room. Elements that rise into the storey above, such as chimneys and risers, only show in the whole project tab; walls always show.

**Limits.** Blender allows 16 isolated views at a time, so taller buildings get tabs for the lowest storeys only, with a warning. Tested on Blender 5.3.1 with Bonsai 0.9.0 on Linux, with IFC4 and IFC2X3 files.

**Safety and speed.** The add-on uses no network, reads and writes no files, asks Blender for no permissions and does not change the IFC. For each version, the tests check that, try damaged projects and interruptions at bad moments, and measure the time on a project of 5,000 pieces. Save your project before trying any new add-on.

**Development.** With Bonsai and the add-on installed:

```sh
blender -b --command extension build --source-dir arqboom_floor_viewer --output-dir dist
python3 tests/run_tests.py --blender blender --zip dist/arqboom_floor_viewer-1.1.1.zip
```

**Licence.** [GPL-3.0-or-later](LICENSE), the same as Bonsai. This is an independent project, not affiliated with Bonsai, IfcOpenShell or the Blender Foundation.
