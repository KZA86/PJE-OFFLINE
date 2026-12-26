# PJe Offline

Leitor de autos para Windows. Abra o PDF integral exportado do PJe, localize uma peça pelo ID e copie a referência da página que está lendo. A leitura e o OCR funcionam no próprio computador.

**Versão 0.3.1** · [Manual e histórico de versões](LEIA-ME.txt)

## Como começar

1. Instale o [Python para Windows](https://www.python.org/downloads/windows/) com Tkinter.
2. No GitHub, clique em **Code → Download ZIP** e extraia a pasta inteira.
3. Execute **Iniciar.bat**. Na primeira abertura, o iniciador usa a internet para instalar o PyMuPDF se essa dependência estiver ausente.
4. Na **Biblioteca**, clique em **Importar PDF** e selecione a exportação do PJe. Para continuar a leitura em outra sessão, abra a miniatura do processo.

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

A biblioteca guarda uma cópia do PDF e sua miniatura em `%LOCALAPPDATA%\PJe Offline\Biblioteca`. As anotações e os favoritos ficam no perfil local do Windows e são vinculados ao conteúdo do PDF. Importar uma cópia idêntica recupera esses registros. Uma nova exportação com conteúdo diferente recebe registros próprios.

O reconhecimento de texto por OCR vale durante a sessão. A busca considera a camada de texto do arquivo e as páginas que você já processou por OCR. A qualidade da digitalização e o formato do índice e dos rodapés podem afetar os resultados. Confira o ID e a paginação antes de citar uma peça. As correções manuais de divisão valem durante a sessão.

## Histórico

As versões disponíveis no Git foram recuperadas de cópias do projeto e organizadas em ordem de evolução. As datas dos commits registram a importação desse histórico. As versões intermediárias estão descritas no [histórico de alterações](LEIA-ME.txt).

## Privacidade ao colaborar

Use documentos fictícios para relatar falhas. Confira o conteúdo de capturas, mensagens de erro e arquivos antes de compartilhá-los. Mantenha processos, bancos de dados, imagens de páginas e anotações pessoais fora do Git.
