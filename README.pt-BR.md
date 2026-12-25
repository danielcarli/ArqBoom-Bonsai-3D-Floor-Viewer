# ArqBoom Bonsai 3D Floor Viewer

*[English](README.md)*

Complemento para o [Blender](https://www.blender.org/) com o [Bonsai](https://bonsaibim.org/). Ele cria uma aba 3D para cada andar do projeto IFC aberto, sem o forro e sem os andares de cima, e mais uma aba com o projeto inteiro. Também mostra cada ambiente isolado.

![Uma aba por andar, no alto da janela](docs/floor-view.png)

O modelo é um só: o que você muda em uma aba muda em todas. O complemento não grava nada no arquivo IFC.

## Instalar

Você precisa do Blender 5.1 ou mais novo, com o Bonsai instalado.

**Com atualizações pelo Blender:**

1. Em **Edit > Preferences > Get Extensions > Repositories**, clique em **+ > Add Remote Repository**.
2. Cole o endereço abaixo e marque **Check for Updates on Startup**.
3. Procure "ArqBoom" e clique em **Install**.

```
https://raw.githubusercontent.com/danielcarli/ArqBoom-Extensions/main/index.json
```

**Pelo arquivo:**

1. Baixe o arquivo [`arqboom_floor_viewer-1.3.1.zip`](dist/arqboom_floor_viewer-1.3.1.zip) (botão **Download raw file**). Não descompacte.
2. Arraste o zip para dentro da janela do Blender e confirme. Outro caminho: **Edit > Preferences > Get Extensions**, seta no canto, **Install from Disk**.

Desinstale essa cópia antes de passar para o endereço acima, porque duas cópias entram em conflito.

## Usar

1. Abra o projeto em **File > Open IFC Project**.
2. No alto da vista 3D, clique em **Floors > Create Floor Views** (com o Blender em português, **Andares > Criar as vistas por andar**).
3. Espere alguns segundos e clique nas abas no alto da janela.

Para ver um só ambiente, abra o menu **Rooms** (**Ambientes**), ao lado de **Floors**, e clique no nome dele. Ele abre na aba do andar dele. Para ver o andar inteiro de novo, clique em **Back to Floor** (**Voltar ao andar**), no mesmo lugar.

![Um ambiente isolado](docs/room-view.png)

### Vista isométrica de um ambiente

Em **Rooms > Isometric View** (**Ambientes > Vista isométrica**), clique no ambiente. Ele aparece em isométrica, sem o forro e sem as duas paredes da frente, com os cortes preenchidos em cinza escuro, como em uma prancha.

![Um ambiente em vista isométrica](docs/isometric-view.png)

- **Turn** (**Girar**) mostra o ambiente a partir do canto seguinte. O primeiro canto é escolhido pelo lado da porta e pela posição dos móveis.
- **Isometric** (**Isométrica**) liga e desliga o corte do ambiente aberto.
- O corte é só visual: as peças continuam inteiras e editáveis. Depois de mover uma parede, use **Floors > Update This View** para o corte acompanhar.

### Mostrar e ocultar

O andar mostra tudo o que passa por ele, como uma chaminé que começa no andar de baixo, cortado no nível do andar de cima. Para tirar algo da frente, use **Visibility** (**Visibilidade**), na mesma barra:

![O painel de visibilidade](docs/visibility.png)

- Clique em uma categoria (paredes, móveis, tubos e dutos...) para ocultar, e clique de novo para mostrar.
- Para ocultar só algumas peças, selecione e clique em **Hide Selected Pieces** (**Ocultar as peças selecionadas**), ou use o botão direito do mouse na vista 3D.
- **Ceilings and coves** (**Forros e sancas**) começa oculto na vista do andar. Ligue na mesma lista.
- **Show Everything Again** (**Mostrar tudo de novo**) traz de volta o que você ocultou.

Cada andar e cada ambiente guarda a sua escolha. Ocultar é só visual: nada muda no arquivo IFC, e a escolha se perde com as abas quando você abre o projeto de novo.

Uma peça nova aparece sozinha na aba do andar dela. Se algo ficar fora do lugar, use **Floors > Update This View**.

As abas não ficam no arquivo IFC. Ao abrir o projeto de novo, crie as vistas outra vez.

## Para o resultado sair bom

- Cada peça precisa estar no seu pavimento (`IfcBuildingStorey`).
- O forro precisa ser `IfcCovering` do tipo `CEILING`. O telhado precisa ser `IfcRoof`, ou `IfcSlab` do tipo `ROOF`. Um forro feito como laje comum continua aparecendo e tapa a vista.
- Cada ambiente precisa ser um `IfcSpace` com volume, dentro do seu pavimento. Sem isso, o menu **Rooms** fica vazio e avisa.
- Na vista normal, as paredes e o piso de um ambiente aparecem inteiros, mesmo quando continuam no ambiente vizinho.

## Limites

- A isométrica mostra o que está modelado: as juntas de um revestimento só aparecem se fizerem parte da peça. Do forro, só aparecem as sancas das duas paredes do fundo.
- Os cortes aparecem nas exibições **Solid** e **Wireframe** do Blender. Em **Material Preview** e **Rendered** a vista também abre, mas o que continua em outros andares, como uma parede externa, aparece com a altura inteira.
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
