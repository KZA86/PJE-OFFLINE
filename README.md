# PJe Offline

Leitor de autos para Windows. Abra o PDF integral exportado do PJe, localize uma peça pelo ID e copie a referência da página que está lendo. A leitura e o OCR funcionam no próprio computador.

**Versão 0.5.0** · [Manual e histórico de versões](LEIA-ME.txt)

## Como começar

1. Baixe o **PJe-Offline-Setup** da [versão mais recente](https://github.com/KZA86/PJE-OFFLINE/releases/latest). Requer Windows 10 ou 11 de 64 bits.
2. Abra o arquivo e siga o assistente. A instalação dispensa Python, internet e senha de administrador. O instalador não tem assinatura digital, e o Windows pode exibir um aviso do SmartScreen.
3. Abra **PJe Offline** pelo menu Iniciar.
4. Na **Biblioteca**, clique em **Importar PDF** e selecione a exportação do PJe. Para continuar a leitura em outra sessão, abra a miniatura do processo.

Para atualizar o programa, feche o leitor e execute o instalador novo. Para remover, use **Aplicativos instalados** no Windows. A biblioteca, as anotações e os favoritos são mantidos nos dois casos.

## Atualizar os autos de um processo

Na biblioteca, clique em **Atualizar autos** na ficha do processo e selecione a nova exportação integral. Se você usar **Importar PDF**, o leitor também pode sugerir uma atualização ao reconhecer o número do processo na capa ou no nome do arquivo.

1. Confira os IDs novos, os que estão em comum e os que ficaram de fora. IDs ausentes podem indicar uma exportação parcial ou mais antiga.
2. Confirme em **Atualizar autos** para guardar a nova versão e copiar anotações, favoritos e a posição de leitura para as páginas correspondentes. A opção **Importar separado** cria outra ficha.
3. Pressione **F4** e marque **Somente peças novas** para ver as peças acrescentadas desde a última versão importada.

O leitor compara o ID da peça, a paginação interna e o conteúdo. Quando a correspondência é incerta, a prévia indica as páginas que precisam de conferência. Abra **Versões** na biblioteca para consultar as marcações no PDF anterior. As edições posteriores das notas ficam vinculadas à versão em que foram feitas.

## Leitura dos autos

Cada peça tem paginação própria. Use o campo **Peça** para navegar dentro do documento selecionado. O campo **PDF** leva diretamente à página da exportação integral, inclusive quando ela pertence a outra peça.

| Ação | Como usar |
| --- | --- |
| Localizar uma peça | Abra **Peças do processo** com **F4** e filtre por ID, nome ou data. |
| Mudar a ordem de leitura | Escolha a ordem por data ou inverta a sequência das peças. Capa e índice ficam no topo. |
| Procurar uma expressão | Pressione **Ctrl+F** e abra um resultado para ir à página. |
| Ler uma digitalização | Use **OCR da página**. O reconhecimento requer o recurso de OCR em português do Windows. |
| Escrever uma nota | Abra **Anotações** com **F6** e salve com **Ctrl+S**. |
| Marcar uma página | Abra **Favoritos** na barra lateral. |
| Citar ou extrair uma peça | Use **Copiar ID/pág.** ou abra **Exportar peça** no menu de ferramentas. |

## Onde ficam os dados

A biblioteca guarda uma cópia do PDF e sua miniatura em `%LOCALAPPDATA%\PJe Offline\Biblioteca`. As anotações e os favoritos ficam no perfil local do Windows e são vinculados ao conteúdo do PDF. Importar uma cópia idêntica recupera esses registros. Ao atualizar os autos, cada versão guarda seu próprio conjunto de marcações.

O texto reconhecido por OCR e as correções de divisão também ficam salvos no perfil local, vinculados ao conteúdo do PDF, e voltam ao reabrir o processo. Ao atualizar os autos, o OCR acompanha as páginas idênticas. As correções de divisão ficam na versão em que foram feitas. A busca considera a camada de texto do arquivo e as páginas que você já processou por OCR. A qualidade da digitalização e o formato do índice e dos rodapés podem afetar os resultados. Confira o ID e a paginação antes de citar uma peça.

Para ver, excluir ou limpar esses registros, abra **Histórico** na biblioteca ou **Histórico de OCR e correções** no menu de ferramentas. **Limpar cache de OCR** apaga só o texto reconhecido, e **Limpar tudo** apaga também as correções. As anotações, os favoritos e os PDFs são mantidos.

## Executar pelo código e gerar o instalador

Com o [Python para Windows](https://www.python.org/downloads/windows/) instalado, **Iniciar.bat** abre o leitor direto do código-fonte.

Para gerar o instalador, instale também o Inno Setup 6 (`winget install JRSoftware.InnoSetup`) e execute:

```powershell
powershell -ExecutionPolicy Bypass -File empacotar.ps1
```

O arquivo sai na pasta `dist`. O número da versão fica no início de `instalador.iss`.

Para executar os testes, use `py -3 -m unittest`.

## Histórico

As versões disponíveis no Git foram recuperadas de cópias do projeto e organizadas em ordem de evolução. As datas dos commits registram a importação desse histórico. As versões intermediárias estão descritas no [histórico de alterações](LEIA-ME.txt).

## Licença

Copyright (C) 2026 KZA86. O PJe Offline é software livre, distribuído sob a [GNU Affero General Public License, versão 3](LICENSE), sem nenhuma garantia. Você pode usar, modificar e repassar o programa. Ao repassá-lo, mantenha esta licença e ofereça o código-fonte. O instalador inclui o código na subpasta `codigo-fonte` da instalação.

O programa usa o [PyMuPDF](https://github.com/pymupdf/PyMuPDF), da Artifex Software, também sob a AGPL 3.

## Privacidade ao colaborar

Use documentos fictícios para relatar falhas. Confira o conteúdo de capturas, mensagens de erro e arquivos antes de compartilhá-los. Mantenha processos, bancos de dados, imagens de páginas e anotações pessoais fora do Git.
